"""Checkout, order, refund, and payout endpoints.

The security boundary that matters most here is which endpoint can grant access
to paid content. Only the webhook path does. A browser redirect to a success URL
proves nothing — anyone can navigate to it — so there is deliberately no
"confirm my payment" endpoint a client can call. The client creates an order and
then waits; entitlement appears when the provider tells the server, out of band,
that money actually moved.

Every write authorizes server-side in the service layer. Read endpoints are
scoped to the acting user's own orders unless the caller is org staff.
"""

import json
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from config.config import get_learnhouse_config
from src.core.events.database import get_db_session
from src.db.commerce.ledger import Payout, PayoutStatus
from src.db.commerce.orders import Order, OrderStatus, PaymentProvider
from src.db.organizations import Organization
from src.db.users import AnonymousUser, APITokenUser, PublicUser
from src.security.auth import get_current_user
from src.security.rbac import (
    authorization_verify_based_on_org_admin_status,
    authorization_verify_if_user_is_anon,
)
from src.services.commerce.ledger_service import creator_balance_minor
from src.services.commerce.orders_service import (
    create_order,
    mark_order_failed,
    mark_order_paid,
    process_refund,
    record_payment_event,
)
from src.services.commerce.payouts_service import (
    approve_payout,
    get_available_balance_minor,
    mark_payout_failed,
    mark_payout_paid,
    request_payout,
)
from src.services.commerce import razorpay_provider as razorpay
from src.services.commerce.webhook_security import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    WebhookVerificationError,
    verify_webhook_signature,
)

router = APIRouter()

CurrentUser = Union[PublicUser, AnonymousUser, APITokenUser]


# --------------------------------------------------------------------------
# Payloads
# --------------------------------------------------------------------------


class CheckoutRequest(BaseModel):
    course_id: int
    price_minor: int = Field(ge=0, description="Price in minor units (paise).")
    currency: str = Field(default="INR", min_length=3, max_length=3)
    # Supplied by the client so a retried submit is recognised as the same
    # attempt rather than creating a second order.
    idempotency_key: str = Field(min_length=8, max_length=128)
    coupon_code: Optional[str] = Field(default=None, max_length=64)
    billing_country: Optional[str] = Field(default=None, min_length=2, max_length=2)


class OrderResponse(BaseModel):
    """Public projection of an order. Provider ids are deliberately omitted."""

    order_uuid: str
    course_id: int
    status: str
    currency: str
    subtotal_minor: int
    discount_minor: int
    tax_minor: int
    total_minor: int
    refunded_minor: int
    invoice_number: Optional[str]

    @classmethod
    def of(cls, order: Order) -> "OrderResponse":
        return cls(
            order_uuid=order.order_uuid,
            course_id=order.course_id,
            status=str(order.status),
            currency=order.currency,
            subtotal_minor=order.subtotal_minor,
            discount_minor=order.discount_minor,
            tax_minor=order.tax_minor,
            total_minor=order.total_minor,
            refunded_minor=order.refunded_minor,
            invoice_number=order.invoice_number,
        )


class RefundRequest(BaseModel):
    amount_minor: int = Field(gt=0)
    reason: Optional[str] = Field(default=None, max_length=1_000)


class PayoutRequestBody(BaseModel):
    amount_minor: int = Field(gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)


class PayoutResponse(BaseModel):
    payout_uuid: str
    creator_user_id: int
    amount_minor: int
    currency: str
    status: str

    @classmethod
    def of(cls, payout: Payout) -> "PayoutResponse":
        return cls(
            payout_uuid=payout.payout_uuid,
            creator_user_id=payout.creator_user_id,
            amount_minor=payout.amount_minor,
            currency=payout.currency,
            status=str(payout.status),
        )


class BalanceResponse(BaseModel):
    available_minor: int
    accrued_minor: int
    currency: str


# --------------------------------------------------------------------------
# Checkout and orders
# --------------------------------------------------------------------------


@router.post(
    "/orgs/{org_id}/checkout",
    response_model=OrderResponse,
    summary="Create a pending order",
    description=(
        "Creates a PENDING order for the calling user. This does NOT grant "
        "access: entitlement is created only when a verified provider webhook "
        "confirms payment. Retrying with the same idempotency_key returns the "
        "existing order rather than creating a duplicate."
    ),
    responses={
        400: {"description": "Invalid coupon, or coupon already used."},
        403: {"description": "Not authenticated."},
        404: {"description": "Course not found in this organization."},
        409: {"description": "Course already purchased."},
    },
)
async def api_create_checkout(
    request: Request,
    org_id: int,
    payload: CheckoutRequest,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
) -> OrderResponse:
    order = await create_order(
        request,
        org_id=org_id,
        course_id=payload.course_id,
        price_minor=payload.price_minor,
        currency=payload.currency,
        idempotency_key=payload.idempotency_key,
        current_user=current_user,
        db_session=db_session,
        provider=PaymentProvider.MANUAL,
        coupon_code=payload.coupon_code,
        billing_country=payload.billing_country,
    )
    return OrderResponse.of(order)


class RazorpayCheckoutResponse(BaseModel):
    """
    Everything a browser needs to open Razorpay Checkout.

    `key_id` is a publishable identifier and safe to expose; `key_secret` is
    never returned. `amount_minor` is echoed so the client cannot decide the
    price — the figure the user is charged is the one the server computed.
    """

    order: OrderResponse
    razorpay_key_id: str
    razorpay_order_id: str
    amount_minor: int
    currency: str


@router.post(
    "/orgs/{org_id}/checkout/razorpay",
    response_model=RazorpayCheckoutResponse,
    summary="Create an order and its matching Razorpay order",
    description=(
        "Creates the local PENDING order, then creates a Razorpay order for the "
        "server-computed total and returns the identifiers needed to open "
        "Razorpay Checkout. Still does NOT grant access — entitlement comes only "
        "from a verified webhook.\n\n"
        "A free order (total 0 after discount) is rejected here: there is nothing "
        "to charge, so it should be enrolled through the free path instead."
    ),
    responses={
        400: {"description": "Free order, invalid coupon, or coupon already used."},
        403: {"description": "Not authenticated."},
        404: {"description": "Course not found in this organization."},
        409: {"description": "Course already purchased."},
        502: {"description": "Razorpay could not be reached or rejected the order."},
        503: {"description": "Razorpay is not configured on this deployment."},
    },
)
async def api_create_razorpay_checkout(
    request: Request,
    org_id: int,
    payload: CheckoutRequest,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
) -> RazorpayCheckoutResponse:
    if not razorpay.is_configured():
        # 503, not 500: the deployment is missing configuration, it is not broken.
        raise HTTPException(
            status_code=503, detail="Razorpay is not configured on this deployment"
        )

    order = await create_order(
        request,
        org_id=org_id,
        course_id=payload.course_id,
        price_minor=payload.price_minor,
        currency=payload.currency,
        idempotency_key=payload.idempotency_key,
        current_user=current_user,
        db_session=db_session,
        provider=PaymentProvider.RAZORPAY,
        coupon_code=payload.coupon_code,
        billing_country=payload.billing_country,
    )

    if order.total_minor <= 0:
        raise HTTPException(
            status_code=400,
            detail="Order total is zero; use free enrolment rather than checkout",
        )

    # Reuse an existing provider order when this local order already has one, so
    # a retried checkout does not create a second Razorpay order for one purchase.
    existing_id = (order.provider_metadata or {}).get("razorpay_order_id")
    if isinstance(existing_id, str) and existing_id:
        return RazorpayCheckoutResponse(
            order=OrderResponse.of(order),
            razorpay_key_id=razorpay.publishable_key_id(),
            razorpay_order_id=existing_id,
            amount_minor=order.total_minor,
            currency=order.currency,
        )

    provider_order = await razorpay.create_provider_order(
        # The server's computed total, never the client's number.
        amount_minor=order.total_minor,
        currency=order.currency,
        # Our order uuid, so a webhook can be mapped back to this order and so
        # reconciliation works even if a webhook is lost entirely.
        receipt=order.order_uuid,
        notes={"course_id": str(order.course_id), "org_id": str(org_id)},
    )

    provider_order_id = provider_order.get("id")
    if not isinstance(provider_order_id, str) or not provider_order_id:
        raise HTTPException(
            status_code=502, detail="Razorpay did not return an order id"
        )

    meta = dict(order.provider_metadata or {})
    meta["razorpay_order_id"] = provider_order_id
    order.provider_metadata = meta
    db_session.add(order)
    await db_session.commit()
    await db_session.refresh(order)

    return RazorpayCheckoutResponse(
        order=OrderResponse.of(order),
        razorpay_key_id=razorpay.publishable_key_id(),
        razorpay_order_id=provider_order_id,
        amount_minor=order.total_minor,
        currency=order.currency,
    )


@router.post(
    "/orgs/{org_id}/payments/razorpay/webhook",
    summary="Handle a verified Razorpay webhook",
    description=(
        "The only path that grants access to paid content for Razorpay orders. "
        "Verifies `X-Razorpay-Signature`, which is HMAC-SHA256 of the raw body "
        "alone using the webhook secret — Razorpay sends no timestamp, so replay "
        "protection comes from event-id idempotency instead. Fails closed when "
        "the webhook secret is unset."
    ),
    responses={
        200: {"description": "Applied, or already applied (replay)."},
        400: {"description": "Malformed body, or no order reference present."},
        401: {"description": "Invalid or missing signature."},
        404: {"description": "Referenced order not found."},
        503: {"description": "Razorpay webhook secret is not configured."},
    },
)
async def api_razorpay_webhook(
    request: Request,
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
) -> dict:
    # Raw bytes, verified before anything is parsed. Razorpay signs the exact
    # body it sent; a re-serialised parse would not produce the same digest.
    raw_body = await request.body()
    try:
        razorpay.verify_webhook_signature(
            body=raw_body, signature=request.headers.get(razorpay.SIGNATURE_HEADER)
        )
    except razorpay.RazorpayNotConfigured as error:
        raise HTTPException(status_code=503, detail=str(error)) from None
    except razorpay.RazorpaySignatureError as error:
        raise HTTPException(status_code=401, detail=str(error)) from None

    try:
        payload = json.loads(raw_body)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Malformed webhook body") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Malformed webhook body")

    extracted = razorpay.extract_event(payload)
    receipt = extracted.get("receipt")
    provider_order_id = extracted.get("provider_order_id")

    order = await _resolve_razorpay_order(
        org_id=org_id,
        receipt=receipt,
        provider_order_id=provider_order_id,
        db_session=db_session,
    )

    # Razorpay's own event id, so order.paid and payment.captured for the same
    # capture are recorded separately but only one settles the order.
    event_id = (
        payload.get("id")
        or extracted.get("payment_id")
        or f"{provider_order_id}:{extracted.get('event')}"
    )

    event, is_new = await record_payment_event(
        org_id=org_id,
        provider=PaymentProvider.RAZORPAY,
        provider_event_id=str(event_id),
        event_type=str(extracted.get("event") or "unknown"),
        payload=payload,
        db_session=db_session,
        order_id=order.id,
    )
    if not is_new:
        await db_session.commit()
        return {"status": "duplicate", "order_status": str(order.status)}

    if razorpay.is_captured_event(extracted.get("event")):
        order = await mark_order_paid(
            order=order,
            db_session=db_session,
            provider_payment_id=extracted.get("payment_id"),
            event=event,
        )
    elif razorpay.is_failed_event(extracted.get("event")):
        order = await mark_order_failed(
            order=order,
            db_session=db_session,
            reason=str(extracted.get("event")),
        )
    else:
        # An event we do not act on (e.g. payment.authorized) is still recorded
        # so reconciliation can see it, but must not change the order.
        event.processed = True
        db_session.add(event)
        await db_session.commit()
        return {"status": "ignored", "order_status": str(order.status)}

    return {"status": "applied", "order_status": str(order.status)}


async def _resolve_razorpay_order(
    *,
    org_id: int,
    receipt: Optional[str],
    provider_order_id: Optional[str],
    db_session: AsyncSession,
) -> Order:
    """
    Map a Razorpay webhook back to a local order.

    Prefers `receipt`, which is our own order uuid and therefore exact. Falls
    back to the stored razorpay_order_id for events whose payload omits the
    receipt. Both lookups are org-scoped so a webhook aimed at one tenant cannot
    settle another tenant's order.
    """
    if receipt:
        order = (
            await db_session.execute(
                select(Order).where(
                    Order.org_id == org_id, Order.order_uuid == receipt
                )
            )
        ).scalars().first()
        if order is not None:
            return order

    if provider_order_id:
        candidates = (
            await db_session.execute(
                select(Order).where(
                    Order.org_id == org_id,
                    Order.provider == PaymentProvider.RAZORPAY,
                )
            )
        ).scalars().all()
        for candidate in candidates:
            if (candidate.provider_metadata or {}).get(
                "razorpay_order_id"
            ) == provider_order_id:
                return candidate

    raise HTTPException(
        status_code=404, detail="No local order matches this webhook"
    )


@router.get(
    "/orgs/{org_id}/orders",
    response_model=list[OrderResponse],
    summary="List the calling user's orders",
)
async def api_list_my_orders(
    request: Request,
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[OrderResponse]:
    await authorization_verify_if_user_is_anon(current_user.id)
    # Scoped to the acting user, so this cannot be used to enumerate other
    # people's purchase history.
    rows = (
        await db_session.execute(
            select(Order)
            .where(Order.org_id == org_id, Order.user_id == current_user.id)
            .order_by(Order.id.desc())  # type: ignore[union-attr]
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return [OrderResponse.of(o) for o in rows]


@router.get(
    "/orgs/{org_id}/orders/{order_uuid}",
    response_model=OrderResponse,
    summary="Get one order",
    description="The caller may read their own order; org admins may read any.",
    responses={403: {"description": "Not the owner and not an org admin."}},
)
async def api_get_order(
    request: Request,
    org_id: int,
    order_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
) -> OrderResponse:
    await authorization_verify_if_user_is_anon(current_user.id)
    order = await _load_order(org_id, order_uuid, db_session)
    if order.user_id != current_user.id:
        # Not the owner, so this must be staff. Raises if not.
        await _require_org_admin(
            request, current_user.id, "read", org_id, db_session
        )
    return OrderResponse.of(order)


async def _require_org_admin(
    request: Request,
    user_id: int,
    action: str,
    org_id: int,
    db_session: AsyncSession,
) -> None:
    """
    Raise 403 unless the caller is an admin/maintainer of this organisation.

    `authorization_verify_based_on_org_admin_status` RETURNS a bool and does not
    raise, and it expects the organisation's *uuid*, not its integer id. Calling
    it and discarding the result silently grants access to everyone — which is
    exactly the bug this wrapper exists to prevent on the refund and payout
    endpoints, where the consequence is anyone being able to move money.
    """
    org = (
        await db_session.execute(
            select(Organization).where(Organization.id == org_id)
        )
    ).scalars().first()
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    allowed = await authorization_verify_based_on_org_admin_status(
        request, user_id, action, org.org_uuid, db_session  # type: ignore[arg-type]
    )
    if not allowed:
        raise HTTPException(
            status_code=403, detail="Organization admin rights are required"
        )


async def _load_order(
    org_id: int, order_uuid: str, db_session: AsyncSession
) -> Order:
    order = (
        await db_session.execute(
            select(Order).where(
                Order.org_id == org_id, Order.order_uuid == order_uuid
            )
        )
    ).scalars().first()
    if order is None:
        # Scoped by org so a caller cannot probe another tenant's orders.
        raise HTTPException(status_code=404, detail="Order not found")
    return order


# --------------------------------------------------------------------------
# Provider webhook — the only path that grants entitlement
# --------------------------------------------------------------------------


class WebhookPayload(BaseModel):
    provider_event_id: str = Field(min_length=1, max_length=255)
    event_type: str = Field(min_length=1, max_length=128)
    order_uuid: str
    provider_payment_id: Optional[str] = None
    raw: dict = Field(default_factory=dict)


@router.post(
    "/orgs/{org_id}/payments/webhook",
    summary="Handle a verified provider payment webhook",
    description=(
        "Applies a payment result to an order. This is the ONLY path that "
        "grants access to paid content — a client-side success redirect is not "
        "trusted. Idempotent: a replayed event is recorded and ignored.\n\n"
        "Requires a valid HMAC-SHA256 signature in `x-payment-signature` over "
        "`{timestamp}.{raw body}`, with `x-payment-timestamp` inside the replay "
        "window. Fails closed when no signing secret is configured."
    ),
    responses={
        200: {"description": "Applied, or already applied (replay)."},
        400: {"description": "Malformed request body."},
        401: {"description": "Missing, expired, or invalid signature."},
        404: {"description": "Order not found."},
    },
)
async def api_payment_webhook(
    request: Request,
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
) -> dict:
    # The body is read and verified as RAW BYTES before anything is parsed or
    # trusted. It is deliberately not declared as a typed parameter: FastAPI
    # would parse it first, and re-serialising a parsed model changes key order
    # and whitespace, so the recomputed HMAC would never match the sender's.
    raw_body = await request.body()

    config = get_learnhouse_config()
    try:
        verify_webhook_signature(
            secret=config.security_config.payment_webhook_secret,
            signature_header=request.headers.get(SIGNATURE_HEADER),
            timestamp_header=request.headers.get(TIMESTAMP_HEADER),
            body=raw_body,
        )
    except WebhookVerificationError as error:
        # 401 with a coarse message. Distinguishing "bad timestamp" from "bad
        # digest" would help an attacker iterate toward a forgery.
        raise HTTPException(status_code=401, detail=str(error)) from None

    try:
        payload = WebhookPayload.model_validate_json(raw_body)
    except ValidationError as error:
        raise HTTPException(
            status_code=400, detail=f"Malformed webhook body: {error.error_count()} error(s)"
        ) from None

    order = await _load_order(org_id, payload.order_uuid, db_session)

    event, is_new = await record_payment_event(
        org_id=org_id,
        provider=order.provider,
        provider_event_id=payload.provider_event_id,
        event_type=payload.event_type,
        payload=payload.raw,
        db_session=db_session,
        order_id=order.id,
    )
    if not is_new:
        await db_session.commit()
        return {"status": "duplicate", "order_status": str(order.status)}

    succeeded = payload.event_type.endswith("succeeded") or payload.event_type in (
        "payment_intent.succeeded",
        "payment.captured",
        "order.paid",
    )

    if succeeded:
        order = await mark_order_paid(
            order=order,
            db_session=db_session,
            provider_payment_id=payload.provider_payment_id,
            event=event,
        )
    else:
        order = await mark_order_failed(
            order=order, db_session=db_session, reason=payload.event_type
        )

    return {"status": "applied", "order_status": str(order.status)}


# --------------------------------------------------------------------------
# Refunds
# --------------------------------------------------------------------------


@router.post(
    "/orgs/{org_id}/orders/{order_uuid}/refund",
    summary="Refund all or part of a paid order",
    description=(
        "Org admins only. The amount is capped server-side at the unrefunded "
        "remainder, so an order can never be refunded for more than it was "
        "charged. Tax and both revenue shares are reversed proportionally."
    ),
    responses={
        400: {"description": "Amount exceeds the refundable remainder."},
        403: {"description": "Not an org admin."},
        409: {"description": "Order is not in a refundable state."},
    },
)
async def api_refund_order(
    request: Request,
    org_id: int,
    order_uuid: str,
    payload: RefundRequest,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
) -> dict:
    await authorization_verify_if_user_is_anon(current_user.id)
    # Refunds move money out; staff only.
    await _require_org_admin(
        request, current_user.id, "update", org_id, db_session
    )
    order = await _load_order(org_id, order_uuid, db_session)
    refund = await process_refund(
        order=order,
        amount_minor=payload.amount_minor,
        db_session=db_session,
        reason=payload.reason,
        requested_by_user_id=current_user.id,
        decided_by_user_id=current_user.id,
    )
    return {
        "refund_uuid": refund.refund_uuid,
        "amount_minor": refund.amount_minor,
        "status": str(refund.status),
    }


# --------------------------------------------------------------------------
# Creator earnings and payouts
# --------------------------------------------------------------------------


@router.get(
    "/orgs/{org_id}/earnings/balance",
    response_model=BalanceResponse,
    summary="The calling creator's balance",
    description=(
        "Available balance excludes payouts already requested or in flight, so "
        "the same balance cannot be withdrawn twice."
    ),
)
async def api_my_balance(
    request: Request,
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
    currency: str = Query(default="INR", min_length=3, max_length=3),
) -> BalanceResponse:
    await authorization_verify_if_user_is_anon(current_user.id)
    # Always the acting user: a creator cannot read a peer's earnings.
    raw = await creator_balance_minor(
        org_id=org_id, creator_user_id=current_user.id, db_session=db_session
    )
    available = await get_available_balance_minor(
        org_id=org_id, creator_user_id=current_user.id, db_session=db_session
    )
    return BalanceResponse(
        available_minor=available,
        accrued_minor=-raw if raw < 0 else 0,
        currency=currency,
    )


@router.post(
    "/orgs/{org_id}/earnings/payouts",
    response_model=PayoutResponse,
    summary="Request a payout of the calling creator's balance",
    responses={
        400: {
            "description": (
                "Payouts not enabled, below minimum, or exceeds available balance."
            )
        },
    },
)
async def api_request_payout(
    request: Request,
    org_id: int,
    payload: PayoutRequestBody,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
) -> PayoutResponse:
    await authorization_verify_if_user_is_anon(current_user.id)
    payout = await request_payout(
        org_id=org_id,
        creator_user_id=current_user.id,
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        requested_by_user_id=current_user.id,
        db_session=db_session,
    )
    return PayoutResponse.of(payout)


@router.post(
    "/orgs/{org_id}/earnings/payouts/{payout_uuid}/approve",
    response_model=PayoutResponse,
    summary="Approve a requested payout",
    description=(
        "Org admins only, and the approver must differ from the requester "
        "(maker-checker). The creator's balance is re-verified here, because it "
        "may have fallen since the request if a refund landed."
    ),
    responses={
        403: {"description": "Not an org admin, or approver is the requester."},
        409: {"description": "Balance no longer covers the payout."},
    },
)
async def api_approve_payout(
    request: Request,
    org_id: int,
    payout_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
) -> PayoutResponse:
    await authorization_verify_if_user_is_anon(current_user.id)
    await _require_org_admin(
        request, current_user.id, "update", org_id, db_session
    )
    payout = await _load_payout(org_id, payout_uuid, db_session)
    payout = await approve_payout(
        payout=payout, approver_user_id=current_user.id, db_session=db_session
    )
    return PayoutResponse.of(payout)


@router.post(
    "/orgs/{org_id}/earnings/payouts/{payout_uuid}/settle",
    response_model=PayoutResponse,
    summary="Mark an approved payout paid or failed",
    description=(
        "Org admins only. Posting to the ledger happens here, at settlement, "
        "not at approval — an approved-but-unsent payout has moved no money."
    ),
)
async def api_settle_payout(
    request: Request,
    org_id: int,
    payout_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: CurrentUser = Depends(get_current_user),
    failed: bool = Query(default=False),
    reason: Optional[str] = Query(default=None, max_length=500),
    provider_payout_id: Optional[str] = Query(default=None, max_length=255),
) -> PayoutResponse:
    await authorization_verify_if_user_is_anon(current_user.id)
    await _require_org_admin(
        request, current_user.id, "update", org_id, db_session
    )
    payout = await _load_payout(org_id, payout_uuid, db_session)
    if failed:
        payout = await mark_payout_failed(
            payout=payout, reason=reason or "unspecified", db_session=db_session
        )
    else:
        payout = await mark_payout_paid(
            payout=payout,
            db_session=db_session,
            provider_payout_id=provider_payout_id,
        )
    return PayoutResponse.of(payout)


async def _load_payout(
    org_id: int, payout_uuid: str, db_session: AsyncSession
) -> Payout:
    payout = (
        await db_session.execute(
            select(Payout).where(
                Payout.org_id == org_id, Payout.payout_uuid == payout_uuid
            )
        )
    ).scalars().first()
    if payout is None:
        raise HTTPException(status_code=404, detail="Payout not found")
    return payout
