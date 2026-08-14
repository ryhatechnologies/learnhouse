"""
Integration tests for the commerce ledger, orders, refunds, and payouts.

The single most important assertion in this file is that every account sums to
zero after each operation. A ledger that does not balance cannot be audited, and
the failure mode is silent: balances look plausible while quietly disagreeing
with the orders that produced them. So each test posts real transactions through
the service layer and then re-derives the totals from the entries.

Importing the commerce models at module scope is required, not incidental: the
test engine builds its schema from `SQLModel.metadata`, so a model that is never
imported has no table.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import func
from sqlmodel import select

from src.db.commerce.ledger import (  # noqa: F401 — registers tables
    CreatorPayoutAccount,
    LedgerAccount,
    LedgerEntry,
    LedgerTransaction,
    LedgerTransactionKind,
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
from src.db.commerce.tax import (  # noqa: F401 — registers tables
    Coupon,
    CouponRedemption,
    DiscountType,
    TaxRule,
)
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipEnum,
    ResourceAuthorshipStatusEnum,
)
from src.services.commerce.ledger_service import (
    EntryDraft,
    LedgerImbalanceError,
    account_balance_minor,
    creator_balance_minor,
    post_transaction,
)
from src.services.commerce.orders_service import (
    mark_order_paid,
    process_refund,
    resolve_tax_rule,
)
from src.services.commerce.payouts_service import (
    approve_payout,
    get_available_balance_minor,
    mark_payout_paid,
    request_payout,
)


async def _sum_all_entries(db, org_id: int) -> int:
    result = await db.execute(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
            LedgerEntry.org_id == org_id
        )
    )
    return int(result.scalar() or 0)


async def _make_creator(db, org, user_id: int, course, share_bps: int = 7_000):
    """Attach a creator authorship to the course and enable payouts."""
    # ResourceAuthor carries no org_id; scoping comes from the course uuid.
    db.add(
        ResourceAuthor(
            resource_uuid=course.course_uuid,
            user_id=user_id,
            authorship=ResourceAuthorshipEnum.CREATOR,
            authorship_status=ResourceAuthorshipStatusEnum.ACTIVE,
            creation_date=str(datetime.utcnow()),
            update_date=str(datetime.utcnow()),
        )
    )
    db.add(
        CreatorPayoutAccount(
            org_id=org.id,
            user_id=user_id,
            revenue_share_bps=share_bps,
            payouts_enabled=True,
            minimum_payout_minor=1,
        )
    )
    await db.commit()


async def _make_order(
    db,
    org,
    user_id: int,
    course_id: int,
    *,
    total_minor: int = 118_000,
    tax_minor: int = 18_000,
    key: str = "k1",
) -> Order:
    order = Order(
        order_uuid=f"order_{key}",
        org_id=org.id,
        user_id=user_id,
        course_id=course_id,
        status=OrderStatus.PENDING,
        currency="INR",
        subtotal_minor=total_minor,
        discount_minor=0,
        tax_minor=tax_minor,
        total_minor=total_minor,
        tax_rate_bps=1_800,
        tax_inclusive=True,
        provider=PaymentProvider.MANUAL,
        idempotency_key=key,
        creation_date=datetime.utcnow(),
        update_date=datetime.utcnow(),
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return order


class TestLedgerBalance:
    async def test_rejects_unbalanced_transaction(self, db, org):
        """An imbalance must be impossible to write, not merely unlikely."""
        with pytest.raises(LedgerImbalanceError):
            await post_transaction(
                org_id=org.id,
                kind=LedgerTransactionKind.ADJUSTMENT,
                dedupe_key="bad-1",
                currency="INR",
                entries=[
                    EntryDraft(account=LedgerAccount.CASH, amount_minor=100),
                    EntryDraft(
                        account=LedgerAccount.PLATFORM_REVENUE, amount_minor=-99
                    ),
                ],
                db_session=db,
            )

    async def test_rejects_empty_transaction(self, db, org):
        with pytest.raises(LedgerImbalanceError):
            await post_transaction(
                org_id=org.id,
                kind=LedgerTransactionKind.ADJUSTMENT,
                dedupe_key="empty",
                currency="INR",
                entries=[],
                db_session=db,
            )

    async def test_dedupe_key_makes_posting_idempotent(self, db, org):
        entries = [
            EntryDraft(account=LedgerAccount.CASH, amount_minor=500),
            EntryDraft(account=LedgerAccount.PLATFORM_REVENUE, amount_minor=-500),
        ]
        first = await post_transaction(
            org_id=org.id,
            kind=LedgerTransactionKind.SALE,
            dedupe_key="same-event",
            currency="INR",
            entries=entries,
            db_session=db,
        )
        await db.commit()
        second = await post_transaction(
            org_id=org.id,
            kind=LedgerTransactionKind.SALE,
            dedupe_key="same-event",
            currency="INR",
            entries=entries,
            db_session=db,
        )
        await db.commit()
        assert first.id == second.id
        # And critically the money was only counted once.
        assert await account_balance_minor(
            org_id=org.id, account=LedgerAccount.CASH, db_session=db
        ) == 500


class TestSale:
    async def test_sale_balances_and_splits_revenue(
        self, db, org, admin_user, regular_user, course
    ):
        await _make_creator(db, org, admin_user.id, course, share_bps=7_000)
        order = await _make_order(
            db, org, regular_user.id, course.id, total_minor=118_000, tax_minor=18_000
        )

        await mark_order_paid(order=order, db_session=db)

        assert order.status == OrderStatus.PAID
        assert order.invoice_number is not None
        # Net of tax is 100000; 70% to creator, 30% to platform.
        assert await creator_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        ) == -70_000
        assert await account_balance_minor(
            org_id=org.id, account=LedgerAccount.PLATFORM_REVENUE, db_session=db
        ) == -30_000
        assert await account_balance_minor(
            org_id=org.id, account=LedgerAccount.TAX_PAYABLE, db_session=db
        ) == -18_000
        # The invariant.
        assert await _sum_all_entries(db, org.id) == 0

    async def test_paying_twice_does_not_double_credit(
        self, db, org, admin_user, regular_user, course
    ):
        """A replayed webhook must not accrue the creator's earnings twice."""
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)

        await mark_order_paid(order=order, db_session=db)
        await mark_order_paid(order=order, db_session=db)

        assert await creator_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        ) == -70_000
        assert await _sum_all_entries(db, org.id) == 0

    async def test_unattributed_sale_accrues_entirely_to_platform(
        self, db, org, regular_user, course
    ):
        """No creator record means no creator credit, and the books still balance."""
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        assert await account_balance_minor(
            org_id=org.id, account=LedgerAccount.PLATFORM_REVENUE, db_session=db
        ) == -100_000
        assert await _sum_all_entries(db, org.id) == 0


class TestEnrolmentGrant:
    """
    The point of a purchase. An earlier version posted the ledger and flipped the
    order to PAID but never created the Trail records, so a customer could be
    charged and receive nothing.
    """

    async def test_paying_grants_enrolment(
        self, db, org, admin_user, regular_user, course
    ):
        from src.db.trail_runs import TrailRun

        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)

        before = (
            await db.execute(
                select(TrailRun).where(
                    TrailRun.user_id == regular_user.id,
                    TrailRun.course_id == course.id,
                )
            )
        ).scalars().all()
        assert len(before) == 0

        await mark_order_paid(order=order, db_session=db)

        after = (
            await db.execute(
                select(TrailRun).where(
                    TrailRun.user_id == regular_user.id,
                    TrailRun.course_id == course.id,
                    TrailRun.org_id == org.id,
                )
            )
        ).scalars().all()
        assert len(after) == 1

    async def test_replayed_webhook_does_not_duplicate_enrolment(
        self, db, org, admin_user, regular_user, course
    ):
        from src.db.trail_runs import TrailRun

        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)

        await mark_order_paid(order=order, db_session=db)
        await mark_order_paid(order=order, db_session=db)

        runs = (
            await db.execute(
                select(TrailRun).where(
                    TrailRun.user_id == regular_user.id,
                    TrailRun.course_id == course.id,
                )
            )
        ).scalars().all()
        assert len(runs) == 1

    async def test_enrolment_reuses_an_existing_trail(
        self, db, org, admin_user, regular_user, course
    ):
        """A user with an existing trail in the org must not get a second one."""
        from src.db.trails import Trail

        await _make_creator(db, org, admin_user.id, course)
        db.add(
            Trail(
                org_id=org.id,
                user_id=regular_user.id,
                trail_uuid="trail_preexisting",
                creation_date=str(datetime.utcnow()),
                update_date=str(datetime.utcnow()),
            )
        )
        await db.commit()

        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        trails = (
            await db.execute(
                select(Trail).where(
                    Trail.org_id == org.id, Trail.user_id == regular_user.id
                )
            )
        ).scalars().all()
        assert len(trails) == 1
        assert trails[0].trail_uuid == "trail_preexisting"


class TestRefund:
    async def test_full_refund_reverses_everything(
        self, db, org, admin_user, regular_user, course
    ):
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        await process_refund(order=order, amount_minor=118_000, db_session=db)

        assert order.status == OrderStatus.REFUNDED
        assert order.refunded_minor == 118_000
        # Everything nets back to nothing.
        assert await creator_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        ) == 0
        assert await account_balance_minor(
            org_id=org.id, account=LedgerAccount.CASH, db_session=db
        ) == 0
        assert await _sum_all_entries(db, org.id) == 0

    async def test_partial_refund_is_proportional(
        self, db, org, admin_user, regular_user, course
    ):
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        await process_refund(order=order, amount_minor=59_000, db_session=db)

        assert order.status == OrderStatus.PARTIALLY_REFUNDED
        # Half the order refunded, so half the tax comes back too, not all or none.
        assert await account_balance_minor(
            org_id=org.id, account=LedgerAccount.TAX_PAYABLE, db_session=db
        ) == -9_000
        assert await _sum_all_entries(db, org.id) == 0

    async def test_cannot_refund_more_than_charged(
        self, db, org, admin_user, regular_user, course
    ):
        from fastapi import HTTPException

        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        await process_refund(order=order, amount_minor=100_000, db_session=db)
        with pytest.raises(HTTPException) as exc:
            # Only 18000 remains refundable.
            await process_refund(order=order, amount_minor=20_000, db_session=db)
        assert exc.value.status_code == 400

    async def test_cannot_refund_unpaid_order(self, db, org, regular_user, course):
        from fastapi import HTTPException

        order = await _make_order(db, org, regular_user.id, course.id)
        with pytest.raises(HTTPException) as exc:
            await process_refund(order=order, amount_minor=1_000, db_session=db)
        assert exc.value.status_code == 409


class TestPayout:
    async def test_payout_clears_balance_and_balances_ledger(
        self, db, org, admin_user, regular_user, course
    ):
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        available = await get_available_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        )
        assert available == 70_000

        payout = await request_payout(
            org_id=org.id,
            creator_user_id=admin_user.id,
            amount_minor=70_000,
            currency="INR",
            requested_by_user_id=admin_user.id,
            db_session=db,
        )
        payout = await approve_payout(
            payout=payout, approver_user_id=regular_user.id, db_session=db
        )
        payout = await mark_payout_paid(payout=payout, db_session=db)

        assert payout.status == PayoutStatus.PAID
        assert await creator_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        ) == 0
        assert await _sum_all_entries(db, org.id) == 0

    async def test_maker_checker_blocks_self_approval(
        self, db, org, admin_user, regular_user, course
    ):
        from fastapi import HTTPException

        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        payout = await request_payout(
            org_id=org.id,
            creator_user_id=admin_user.id,
            amount_minor=70_000,
            currency="INR",
            requested_by_user_id=admin_user.id,
            db_session=db,
        )
        with pytest.raises(HTTPException) as exc:
            await approve_payout(
                payout=payout, approver_user_id=admin_user.id, db_session=db
            )
        assert exc.value.status_code == 403

    async def test_cannot_request_more_than_available(
        self, db, org, admin_user, regular_user, course
    ):
        from fastapi import HTTPException

        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        with pytest.raises(HTTPException) as exc:
            await request_payout(
                org_id=org.id,
                creator_user_id=admin_user.id,
                amount_minor=70_001,
                currency="INR",
                requested_by_user_id=admin_user.id,
                db_session=db,
            )
        assert exc.value.status_code == 400

    async def test_in_flight_payout_reduces_available_balance(
        self, db, org, admin_user, regular_user, course
    ):
        """A creator must not be able to withdraw the same balance twice."""
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        await request_payout(
            org_id=org.id,
            creator_user_id=admin_user.id,
            amount_minor=40_000,
            currency="INR",
            requested_by_user_id=admin_user.id,
            db_session=db,
        )
        remaining = await get_available_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        )
        assert remaining == 30_000

    async def test_refund_after_request_blocks_approval(
        self, db, org, admin_user, regular_user, course
    ):
        """
        The balance check at approval time is what stops paying out money the
        platform no longer holds.
        """
        from fastapi import HTTPException

        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        payout = await request_payout(
            org_id=org.id,
            creator_user_id=admin_user.id,
            amount_minor=70_000,
            currency="INR",
            requested_by_user_id=admin_user.id,
            db_session=db,
        )
        # The customer refunds before the payout is approved.
        await process_refund(order=order, amount_minor=118_000, db_session=db)

        with pytest.raises(HTTPException) as exc:
            await approve_payout(
                payout=payout, approver_user_id=regular_user.id, db_session=db
            )
        assert exc.value.status_code == 409
        assert await _sum_all_entries(db, org.id) == 0

    async def test_paying_twice_does_not_double_debit(
        self, db, org, admin_user, regular_user, course
    ):
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        payout = await request_payout(
            org_id=org.id,
            creator_user_id=admin_user.id,
            amount_minor=70_000,
            currency="INR",
            requested_by_user_id=admin_user.id,
            db_session=db,
        )
        payout = await approve_payout(
            payout=payout, approver_user_id=regular_user.id, db_session=db
        )
        await mark_payout_paid(payout=payout, db_session=db)
        await mark_payout_paid(payout=payout, db_session=db)

        assert await creator_balance_minor(
            org_id=org.id, creator_user_id=admin_user.id, db_session=db
        ) == 0
        assert await _sum_all_entries(db, org.id) == 0


class TestTaxRules:
    async def test_prefers_country_match_over_default(self, db, org):
        db.add(
            TaxRule(
                org_id=org.id,
                country=None,
                name="Default",
                rate_bps=0,
                inclusive=True,
                effective_from=datetime.utcnow() - timedelta(days=10),
            )
        )
        db.add(
            TaxRule(
                org_id=org.id,
                country="IN",
                name="GST",
                rate_bps=1_800,
                inclusive=True,
                effective_from=datetime.utcnow() - timedelta(days=10),
            )
        )
        await db.commit()

        rule = await resolve_tax_rule(org_id=org.id, country="IN", db_session=db)
        assert rule is not None and rule.rate_bps == 1_800

        fallback = await resolve_tax_rule(org_id=org.id, country="US", db_session=db)
        assert fallback is not None and fallback.rate_bps == 0

    async def test_expired_rule_is_not_applied(self, db, org):
        now = datetime.utcnow()
        db.add(
            TaxRule(
                org_id=org.id,
                country="IN",
                name="Old GST",
                rate_bps=1_200,
                inclusive=True,
                effective_from=now - timedelta(days=100),
                effective_to=now - timedelta(days=1),
            )
        )
        await db.commit()
        assert await resolve_tax_rule(org_id=org.id, country="IN", db_session=db) is None

    async def test_no_rule_means_no_tax(self, db, org):
        assert await resolve_tax_rule(org_id=org.id, country="IN", db_session=db) is None


class TestTenantIsolation:
    async def test_balances_do_not_leak_across_orgs(
        self, db, org, other_org, admin_user, regular_user, course
    ):
        await _make_creator(db, org, admin_user.id, course)
        order = await _make_order(db, org, regular_user.id, course.id)
        await mark_order_paid(order=order, db_session=db)

        # Same creator id, different org: must see nothing.
        assert await creator_balance_minor(
            org_id=other_org.id, creator_user_id=admin_user.id, db_session=db
        ) == 0
        assert await _sum_all_entries(db, other_org.id) == 0
