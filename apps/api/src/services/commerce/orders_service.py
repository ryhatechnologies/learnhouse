"""
Checkout, payment confirmation, refunds, and enrolment grants.

Three invariants drive the design here, and every one of them exists because the
naive version is wrong in production:

1. **Only a verified provider webhook grants access.** A browser redirect to a
   success URL proves nothing — a user can navigate there directly. So
   `mark_order_paid` is the sole path that creates an enrolment, and it is
   reached from webhook handling, never from a client callback.

2. **Every money-moving operation is idempotent.** Providers retry webhooks and
   do not guarantee ordering or exactly-once delivery. Orders dedupe on
   `idempotency_key`, events dedupe on `(provider, provider_event_id)`, and
   ledger postings dedupe on their own key, so a replay is a no-op instead of a
   double charge or a double payout accrual.

3. **The ledger is written in the same database transaction as the state change
   that justifies it.** A paid order without its ledger entries, or vice versa,
   is unreconcilable. They commit together or not at all.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional, Union
from uuid import uuid4

from fastapi import HTTPException, Request
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.db.commerce.ledger import (
    CreatorPayoutAccount,
    LedgerAccount,
    LedgerTransactionKind,
)
from src.db.commerce.orders import (
    Order,
    OrderStatus,
    PaymentEvent,
    PaymentProvider,
    Refund,
    RefundStatus,
)
from src.db.commerce.tax import Coupon, CouponRedemption, DiscountType, TaxRule
from src.db.courses.courses import Course
from src.db.users import AnonymousUser, APITokenUser, PublicUser
from src.security.rbac import authorization_verify_if_user_is_anon
from src.services.commerce.ledger_service import EntryDraft, post_transaction
from src.services.commerce.money import (
    BPS_DIVISOR,
    apply_fixed_discount,
    apply_percent_discount,
    compute_order_total,
    split_revenue,
)

CurrentUser = Union[PublicUser, AnonymousUser, APITokenUser]


# --------------------------------------------------------------------------
# Tax and coupon resolution
# --------------------------------------------------------------------------


async def resolve_tax_rule(
    *,
    org_id: int,
    country: Optional[str],
    db_session: AsyncSession,
    at: Optional[datetime] = None,
) -> Optional[TaxRule]:
    """
    Find the tax rule in force for a country at a point in time.

    Prefers an exact country match and falls back to the organisation's default
    rule (country IS NULL). Time-bounded so a historical order can be
    recomputed with the rate that applied when it was charged rather than
    today's rate.
    """
    moment = at or datetime.utcnow()
    candidates = (
        await db_session.execute(
            select(TaxRule).where(
                TaxRule.org_id == org_id,
                TaxRule.effective_from <= moment,
            )
        )
    ).scalars().all()

    applicable = [
        rule
        for rule in candidates
        if rule.effective_to is None or rule.effective_to > moment
    ]
    if not applicable:
        return None

    if country is not None:
        exact = [r for r in applicable if r.country == country]
        if exact:
            return max(exact, key=lambda r: r.effective_from)

    default = [r for r in applicable if r.country is None]
    if default:
        return max(default, key=lambda r: r.effective_from)
    return None


async def _resolve_coupon_discount(
    *,
    org_id: int,
    code: Optional[str],
    course_id: int,
    user_id: int,
    subtotal_minor: int,
    db_session: AsyncSession,
) -> tuple[Optional[Coupon], int]:
    """
    Validate a coupon and return it with its discount amount.

    Rejects rather than silently ignoring an invalid code: a customer who typed a
    code expects to be told it did not apply, not to be charged full price with
    no explanation.
    """
    if not code:
        return None, 0

    coupon = (
        await db_session.execute(
            select(Coupon).where(Coupon.org_id == org_id, Coupon.code == code)
        )
    ).scalars().first()

    if coupon is None or not coupon.active:
        raise HTTPException(status_code=400, detail="Coupon is not valid")

    now = datetime.utcnow()
    if coupon.starts_at is not None and coupon.starts_at > now:
        raise HTTPException(status_code=400, detail="Coupon is not yet active")
    if coupon.expires_at is not None and coupon.expires_at <= now:
        raise HTTPException(status_code=400, detail="Coupon has expired")
    if coupon.course_id is not None and coupon.course_id != course_id:
        raise HTTPException(
            status_code=400, detail="Coupon does not apply to this course"
        )
    if (
        coupon.max_redemptions is not None
        and coupon.redeemed_count >= coupon.max_redemptions
    ):
        raise HTTPException(
            status_code=400, detail="Coupon redemption limit reached"
        )

    already = (
        await db_session.execute(
            select(CouponRedemption).where(
                CouponRedemption.coupon_id == coupon.id,
                CouponRedemption.user_id == user_id,
            )
        )
    ).scalars().first()
    if already is not None:
        raise HTTPException(status_code=400, detail="Coupon already used")

    if coupon.discount_type == DiscountType.PERCENT:
        discount = apply_percent_discount(subtotal_minor, coupon.discount_value)
    else:
        discount = apply_fixed_discount(subtotal_minor, coupon.discount_value)
    return coupon, discount


# --------------------------------------------------------------------------
# Checkout
# --------------------------------------------------------------------------


async def create_order(
    request: Request,
    *,
    org_id: int,
    course_id: int,
    price_minor: int,
    currency: str,
    idempotency_key: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
    provider: PaymentProvider = PaymentProvider.MANUAL,
    coupon_code: Optional[str] = None,
    billing_country: Optional[str] = None,
) -> Order:
    """
    Create a PENDING order for the acting user.

    The order row is written before any provider call so that a process crash
    mid-checkout leaves a reconcilable record rather than a charge with nothing
    to attach it to.

    Returns the existing order when `idempotency_key` has been seen, which makes
    a double-submitted checkout safe.
    """
    await authorization_verify_if_user_is_anon(current_user.id)
    user_id = current_user.id

    existing = (
        await db_session.execute(
            select(Order).where(
                Order.org_id == org_id,
                Order.idempotency_key == idempotency_key,
            )
        )
    ).scalars().first()
    if existing is not None:
        return existing

    course = (
        await db_session.execute(
            select(Course).where(Course.id == course_id, Course.org_id == org_id)
        )
    ).scalars().first()
    if course is None:
        # Scoped by org so a caller cannot probe for courses in another tenant.
        raise HTTPException(status_code=404, detail="Course not found")

    # Refuse a second purchase of something the user already owns.
    owned = (
        await db_session.execute(
            select(Order).where(
                Order.org_id == org_id,
                Order.user_id == user_id,
                Order.course_id == course_id,
                Order.status.in_(  # type: ignore[attr-defined]
                    [
                        OrderStatus.PAID,
                        OrderStatus.PARTIALLY_REFUNDED,
                        OrderStatus.REFUND_PENDING,
                    ]
                ),
            )
        )
    ).scalars().first()
    if owned is not None:
        raise HTTPException(status_code=409, detail="Course already purchased")

    coupon, discount_minor = await _resolve_coupon_discount(
        org_id=org_id,
        code=coupon_code,
        course_id=course_id,
        user_id=user_id,
        subtotal_minor=price_minor,
        db_session=db_session,
    )

    tax_rule = await resolve_tax_rule(
        org_id=org_id, country=billing_country, db_session=db_session
    )
    tax_rate_bps = tax_rule.rate_bps if tax_rule else 0
    tax_inclusive = tax_rule.inclusive if tax_rule else True

    money = compute_order_total(
        subtotal_minor=price_minor,
        discount_minor=discount_minor,
        tax_rate_bps=tax_rate_bps,
        tax_inclusive=tax_inclusive,
    )

    order = Order(
        order_uuid=f"order_{uuid4()}",
        org_id=org_id,
        user_id=user_id,
        course_id=course_id,
        status=OrderStatus.PENDING,
        currency=currency,
        subtotal_minor=money["subtotal_minor"],
        discount_minor=money["discount_minor"],
        tax_minor=money["tax_minor"],
        total_minor=money["total_minor"],
        tax_rate_bps=tax_rate_bps,
        tax_inclusive=tax_inclusive,
        tax_country=billing_country,
        coupon_code=coupon.code if coupon else None,
        provider=provider,
        idempotency_key=idempotency_key,
        billing_country=billing_country,
        creation_date=datetime.utcnow(),
        update_date=datetime.utcnow(),
    )
    db_session.add(order)
    await db_session.flush()

    if coupon is not None:
        db_session.add(
            CouponRedemption(
                org_id=org_id,
                coupon_id=coupon.id,  # type: ignore[arg-type]
                user_id=user_id,
                order_id=order.id,
                discount_minor=discount_minor,
                creation_date=datetime.utcnow(),
            )
        )
        coupon.redeemed_count += 1
        db_session.add(coupon)
        await db_session.flush()

    await db_session.commit()
    await db_session.refresh(order)
    return order


# --------------------------------------------------------------------------
# Payment confirmation
# --------------------------------------------------------------------------


async def record_payment_event(
    *,
    org_id: int,
    provider: PaymentProvider,
    provider_event_id: str,
    event_type: str,
    payload: dict,
    db_session: AsyncSession,
    order_id: Optional[int] = None,
) -> tuple[PaymentEvent, bool]:
    """
    Persist a provider webhook before acting on it.

    Returns `(event, is_new)`. `is_new` is False for a replay, which the caller
    must treat as "already handled" and skip. Recording first means a crash
    between receipt and application is visible to reconciliation rather than
    losing the event entirely.
    """
    existing = (
        await db_session.execute(
            select(PaymentEvent).where(
                PaymentEvent.provider == provider,
                PaymentEvent.provider_event_id == provider_event_id,
            )
        )
    ).scalars().first()
    if existing is not None:
        return existing, False

    event = PaymentEvent(
        org_id=org_id,
        order_id=order_id,
        provider=provider,
        provider_event_id=provider_event_id,
        event_type=event_type,
        payload=payload,
        processed=False,
        creation_date=datetime.utcnow(),
    )
    db_session.add(event)
    await db_session.flush()
    return event, True


async def mark_order_paid(
    *,
    order: Order,
    db_session: AsyncSession,
    provider_payment_id: Optional[str] = None,
    event: Optional[PaymentEvent] = None,
) -> Order:
    """
    Settle a PENDING order: post the sale to the ledger and grant enrolment.

    This is the only function that grants access, and it is only reachable from
    verified webhook handling — never from a client-supplied success redirect.

    Idempotent: an already-PAID order returns unchanged, so a duplicated webhook
    cannot accrue the creator's earnings twice.
    """
    if order.status == OrderStatus.PAID:
        return order
    if order.status not in (OrderStatus.PENDING, OrderStatus.FAILED):
        raise HTTPException(
            status_code=409,
            detail=f"Order cannot move from {order.status} to PAID",
        )

    creator_user_id = await _course_creator_user_id(
        org_id=order.org_id, course_id=order.course_id, db_session=db_session
    )
    share_bps = await _creator_share_bps(
        org_id=order.org_id, user_id=creator_user_id, db_session=db_session
    )

    net_minor = order.total_minor - order.tax_minor
    split = split_revenue(net_minor, share_bps)

    # CASH in, offset by tax owed, the creator's payable, and platform revenue.
    # These four sum to zero, which post_transaction enforces.
    entries = [
        EntryDraft(account=LedgerAccount.CASH, amount_minor=order.total_minor),
        EntryDraft(account=LedgerAccount.TAX_PAYABLE, amount_minor=-order.tax_minor),
        EntryDraft(
            account=LedgerAccount.CREATOR_PAYABLE,
            amount_minor=-split["creator_minor"],
            creator_user_id=creator_user_id,
        ),
        EntryDraft(
            account=LedgerAccount.PLATFORM_REVENUE,
            amount_minor=-split["platform_minor"],
        ),
    ]

    await post_transaction(
        org_id=order.org_id,
        kind=LedgerTransactionKind.SALE,
        # Keyed on the order, so replaying any number of webhooks for the same
        # order still yields exactly one sale posting.
        dedupe_key=f"sale:order:{order.id}",
        currency=order.currency,
        entries=entries,
        order_id=order.id,
        db_session=db_session,
        memo=f"Sale of course {order.course_id}",
    )

    order.status = OrderStatus.PAID
    order.paid_at = datetime.utcnow()
    order.update_date = datetime.utcnow()
    if provider_payment_id:
        order.provider_payment_id = provider_payment_id
    if order.invoice_number is None:
        order.invoice_number = await _next_invoice_number(
            org_id=order.org_id, db_session=db_session
        )
    db_session.add(order)

    # The actual point of the purchase. Without this the customer is charged and
    # receives nothing.
    await _grant_enrolment(
        org_id=order.org_id,
        user_id=order.user_id,
        course_id=order.course_id,
        db_session=db_session,
    )

    if event is not None:
        event.processed = True
        event.processed_at = datetime.utcnow()
        event.order_id = order.id
        db_session.add(event)

    # Ledger, order state, and enrolment commit together.
    await db_session.commit()
    await db_session.refresh(order)
    return order


async def _grant_enrolment(
    *, org_id: int, user_id: int, course_id: int, db_session: AsyncSession
) -> None:
    """
    Create the Trail/TrailRun records that constitute access to a course.

    Deliberately does not call `trail.add_course_to_trail`: that function takes a
    `Request` and performs an RBAC access check against the calling user. Neither
    is available or appropriate here. This runs from webhook handling where there
    is no user request, and the *payment* is the authorisation — requiring prior
    read access would refuse to enrol the very person who just paid.

    Idempotent. A Trail is created if the user has none in this organisation, and
    a TrailRun is only added when one does not already exist, so a replayed
    webhook cannot produce duplicate runs. (TrailRun also carries a unique
    constraint on (trail, course, user), which closes the concurrent-insert
    window.)

    Does not commit: the caller commits this together with the order status
    change and the ledger posting, so access and money always agree.
    """
    from src.db.trail_runs import TrailRun
    from src.db.trails import Trail

    trail = (
        await db_session.execute(
            select(Trail).where(Trail.org_id == org_id, Trail.user_id == user_id)
        )
    ).scalars().first()

    if trail is None:
        trail = Trail(
            org_id=org_id,
            user_id=user_id,
            trail_uuid=f"trail_{uuid4()}",
            creation_date=str(datetime.utcnow()),
            update_date=str(datetime.utcnow()),
        )
        db_session.add(trail)
        await db_session.flush()

    existing_run = (
        await db_session.execute(
            select(TrailRun).where(
                TrailRun.trail_id == trail.id,
                TrailRun.course_id == course_id,
                TrailRun.user_id == user_id,
            )
        )
    ).scalars().first()
    if existing_run is not None:
        return

    db_session.add(
        TrailRun(
            trail_id=trail.id if trail.id is not None else 0,
            course_id=course_id,
            org_id=org_id,
            user_id=user_id,
            creation_date=str(datetime.utcnow()),
            update_date=str(datetime.utcnow()),
        )
    )
    await db_session.flush()


async def _next_invoice_number(*, org_id: int, db_session: AsyncSession) -> str:
    """
    Assign a per-organisation invoice number.

    Counts only paid orders, so abandoned checkouts leave no gaps in the
    sequence. Not suitable for high concurrency as-is: a production deployment
    should back this with a database sequence to remove the read-then-write race.
    """
    count = await db_session.execute(
        select(func.count(Order.id)).where(
            Order.org_id == org_id, Order.invoice_number.is_not(None)  # type: ignore[union-attr]
        )
    )
    nth = int(count.scalar() or 0) + 1
    year = datetime.utcnow().year
    return f"INV-{year}-{org_id}-{nth:06d}"


async def _course_creator_user_id(
    *, org_id: int, course_id: int, db_session: AsyncSession
) -> Optional[int]:
    """
    The user who should be credited for a sale of this specific course.

    Matches only an ACTIVE CREATOR authorship record for this exact course,
    scoped to the organisation. Returns None when no such record exists, in
    which case the revenue accrues entirely to the platform and can be corrected
    later with an adjustment posting.

    There is deliberately no "any author in the org" fallback. Picking an
    arbitrary author would silently pay one creator for another creator's sale,
    and unlike an unattributed sale that is not recoverable by an adjustment —
    the money has already left for the wrong account. An unattributed sale is
    recoverable; a misattributed one is a dispute.
    """
    from src.db.resource_authors import (
        ResourceAuthor,
        ResourceAuthorshipEnum,
        ResourceAuthorshipStatusEnum,
    )

    course = (
        await db_session.execute(
            select(Course).where(Course.id == course_id, Course.org_id == org_id)
        )
    ).scalars().first()
    if course is None:
        return None

    # ResourceAuthor has no org_id column of its own. Tenant scoping is still
    # enforced: the course above was loaded with an org_id filter, and
    # resource_uuid is that course's globally unique uuid, so this can only
    # match authorship rows for a course in the caller's organisation.
    creator = (
        await db_session.execute(
            select(ResourceAuthor).where(
                ResourceAuthor.resource_uuid == course.course_uuid,
                ResourceAuthor.authorship == ResourceAuthorshipEnum.CREATOR,
                ResourceAuthor.authorship_status
                == ResourceAuthorshipStatusEnum.ACTIVE,
            )
        )
    ).scalars().first()
    return creator.user_id if creator is not None else None


async def _creator_share_bps(
    *, org_id: int, user_id: Optional[int], db_session: AsyncSession
) -> int:
    """Creator's configured revenue share, defaulting to 70%."""
    if user_id is None:
        return 0
    account = (
        await db_session.execute(
            select(CreatorPayoutAccount).where(
                CreatorPayoutAccount.org_id == org_id,
                CreatorPayoutAccount.user_id == user_id,
            )
        )
    ).scalars().first()
    if account is None:
        return 7_000
    if not 0 <= account.revenue_share_bps <= BPS_DIVISOR:
        raise HTTPException(
            status_code=500,
            detail="Creator revenue share is out of range",
        )
    return account.revenue_share_bps


async def mark_order_failed(
    *, order: Order, db_session: AsyncSession, reason: Optional[str] = None
) -> Order:
    """Mark a PENDING order failed. No ledger effect: no money moved."""
    if order.status == OrderStatus.PAID:
        raise HTTPException(
            status_code=409, detail="A paid order cannot be marked failed"
        )
    order.status = OrderStatus.FAILED
    order.update_date = datetime.utcnow()
    if reason:
        meta = dict(order.provider_metadata or {})
        meta["failure_reason"] = reason
        order.provider_metadata = meta
    db_session.add(order)
    await db_session.commit()
    await db_session.refresh(order)
    return order


# --------------------------------------------------------------------------
# Refunds
# --------------------------------------------------------------------------


async def process_refund(
    *,
    order: Order,
    amount_minor: int,
    db_session: AsyncSession,
    reason: Optional[str] = None,
    requested_by_user_id: Optional[int] = None,
    decided_by_user_id: Optional[int] = None,
) -> Refund:
    """
    Refund all or part of a paid order and reverse the corresponding revenue.

    The refund is capped at the unrefunded remainder, enforced against
    `refunded_minor` rather than a client-supplied figure, so an order can never
    be refunded for more than it was charged.

    Tax and both revenue shares are reversed in the same proportion as the
    original sale. Deducting only the creator's side would leave the platform
    holding tax it has already refunded to the customer.
    """
    if order.status not in (
        OrderStatus.PAID,
        OrderStatus.PARTIALLY_REFUNDED,
        OrderStatus.REFUND_PENDING,
    ):
        raise HTTPException(status_code=409, detail="Only a paid order can be refunded")
    if amount_minor <= 0:
        raise HTTPException(status_code=400, detail="Refund amount must be positive")

    remaining = order.total_minor - order.refunded_minor
    if amount_minor > remaining:
        raise HTTPException(
            status_code=400,
            detail=f"Refund exceeds refundable remainder ({remaining} minor units)",
        )

    creator_user_id = await _course_creator_user_id(
        org_id=order.org_id, course_id=order.course_id, db_session=db_session
    )
    share_bps = await _creator_share_bps(
        org_id=order.org_id, user_id=creator_user_id, db_session=db_session
    )

    # Reverse tax in the same ratio the original order carried it, so a partial
    # refund returns a proportional share of tax rather than all or none.
    if order.total_minor > 0:
        tax_component = (
            order.tax_minor * amount_minor + order.total_minor // 2
        ) // order.total_minor
    else:
        tax_component = 0
    net_component = amount_minor - tax_component
    split = split_revenue(net_component, share_bps)

    refund = Refund(
        refund_uuid=f"refund_{uuid4()}",
        org_id=order.org_id,
        order_id=order.id,  # type: ignore[arg-type]
        amount_minor=amount_minor,
        currency=order.currency,
        reason=reason,
        status=RefundStatus.PROCESSED,
        requested_by_user_id=requested_by_user_id,
        decided_by_user_id=decided_by_user_id,
        creation_date=datetime.utcnow(),
        update_date=datetime.utcnow(),
    )
    db_session.add(refund)
    await db_session.flush()

    entries = [
        EntryDraft(account=LedgerAccount.CASH, amount_minor=-amount_minor),
        EntryDraft(account=LedgerAccount.TAX_PAYABLE, amount_minor=tax_component),
        EntryDraft(
            account=LedgerAccount.CREATOR_PAYABLE,
            amount_minor=split["creator_minor"],
            creator_user_id=creator_user_id,
        ),
        EntryDraft(
            account=LedgerAccount.PLATFORM_REVENUE,
            amount_minor=split["platform_minor"],
        ),
    ]
    await post_transaction(
        org_id=order.org_id,
        kind=LedgerTransactionKind.REFUND,
        dedupe_key=f"refund:{refund.refund_uuid}",
        currency=order.currency,
        entries=entries,
        order_id=order.id,
        db_session=db_session,
        memo=f"Refund for order {order.order_uuid}",
    )

    order.refunded_minor += amount_minor
    order.status = (
        OrderStatus.REFUNDED
        if order.refunded_minor >= order.total_minor
        else OrderStatus.PARTIALLY_REFUNDED
    )
    order.update_date = datetime.utcnow()
    db_session.add(order)

    await db_session.commit()
    await db_session.refresh(refund)
    return refund
