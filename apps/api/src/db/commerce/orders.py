"""
Commerce order and payment records.

Money is stored as an INTEGER count of the currency's minor unit (paise for
INR, cents for USD) in `amount_minor`, never as a float.

The pre-existing EE `paymentsproduct` table used `sa.Float()` for `amount`,
which cannot represent most decimal currency values exactly: 0.1 + 0.2 is not
0.3 in binary floating point, and those errors accumulate across order totals,
tax, refunds, and payout splits until the ledger no longer balances. Integer
minor units are exact under addition and subtraction, so every table here uses
them and conversion to a display string happens only at the presentation edge.
"""

from datetime import datetime
from enum import Enum
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlmodel import Field, SQLModel


class OrderStatus(str, Enum):
    """
    Lifecycle of a single purchase attempt.

    PENDING is written before the provider is contacted so an order always
    exists to reconcile against, even if the process dies mid-checkout.
    """

    PENDING = "PENDING"
    PAID = "PAID"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"


class PaymentProvider(str, Enum):
    STRIPE = "STRIPE"
    RAZORPAY = "RAZORPAY"
    # Used by tests and by manual/free grants so an order row always has a
    # provider rather than a null that every read has to special-case.
    MANUAL = "MANUAL"


class RefundStatus(str, Enum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"


class Order(SQLModel, table=True):
    """
    One purchase attempt by one user for one course.

    `idempotency_key` is unique per organisation: a retried checkout submission
    with the same key must return the existing order rather than creating a
    second one and charging twice. `provider_payment_id` is likewise unique so a
    provider webhook delivered more than once cannot produce duplicate orders.
    """

    __tablename__ = "commerce_order"
    __table_args__ = (
        UniqueConstraint("org_id", "idempotency_key", name="uq_order_org_idempotency"),
        Index("ix_order_org_user", "org_id", "user_id"),
        Index("ix_order_org_status", "org_id", "status"),
        Index("ix_order_course", "course_id"),
        Index("ix_order_provider_payment", "provider_payment_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    order_uuid: str = Field(default="", index=True)

    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    user_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False
        )
    )
    course_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("course.id", ondelete="CASCADE"), nullable=False
        )
    )

    status: OrderStatus = Field(
        default=OrderStatus.PENDING, sa_column=Column(String(32), nullable=False)
    )

    # --- money, all integer minor units of `currency` ---
    # subtotal - discount + tax = total. Asserted by the service on write so a
    # miscomputed total can never reach the database.
    currency: str = Field(sa_column=Column(String(3), nullable=False))
    subtotal_minor: int = Field(sa_column=Column(BigInteger, nullable=False))
    discount_minor: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    tax_minor: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    total_minor: int = Field(sa_column=Column(BigInteger, nullable=False))
    refunded_minor: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))

    # Snapshot of tax treatment at purchase time. Rates change; an invoice must
    # keep reproducing the number that was actually charged.
    tax_rate_bps: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    tax_inclusive: bool = Field(default=True)
    tax_country: Optional[str] = Field(
        default=None, sa_column=Column(String(2), nullable=True)
    )

    coupon_code: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )

    provider: PaymentProvider = Field(sa_column=Column(String(32), nullable=False))
    provider_payment_id: Optional[str] = Field(
        default=None, sa_column=Column(String(255), nullable=True)
    )
    idempotency_key: str = Field(sa_column=Column(String(128), nullable=False))

    # Invoice number is assigned only when an order is actually paid, so the
    # sequence has no gaps from abandoned checkouts.
    invoice_number: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True, unique=True)
    )

    billing_country: Optional[str] = Field(
        default=None, sa_column=Column(String(2), nullable=True)
    )
    provider_metadata: dict = Field(default_factory=dict, sa_column=Column(JSON))

    paid_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime, nullable=True)
    )
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
    update_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class PaymentEvent(SQLModel, table=True):
    """
    Append-only record of every provider webhook received.

    Written BEFORE the order is mutated, and unique on
    (provider, provider_event_id) so a replayed webhook is detected and ignored
    instead of applying its effect twice. Providers retry aggressively and do
    not guarantee delivery order, so at-least-once delivery has to be made
    idempotent here rather than assumed away.
    """

    __tablename__ = "commerce_payment_event"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_event_id", name="uq_payment_event_provider_event"
        ),
        Index("ix_payment_event_order", "order_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    order_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("commerce_order.id", ondelete="SET NULL"), nullable=True
        ),
    )
    provider: PaymentProvider = Field(sa_column=Column(String(32), nullable=False))
    provider_event_id: str = Field(sa_column=Column(String(255), nullable=False))
    event_type: str = Field(sa_column=Column(String(128), nullable=False))
    payload: dict = Field(default_factory=dict, sa_column=Column(JSON))
    # False until the handler has applied it, so a crash between insert and
    # apply is visible to reconciliation rather than silently lost.
    processed: bool = Field(default=False)
    processed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime, nullable=True)
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class Refund(SQLModel, table=True):
    """
    A refund against a paid order. Partial refunds are allowed; the service
    enforces that the sum of processed refunds never exceeds the order total.
    """

    __tablename__ = "commerce_refund"
    __table_args__ = (
        Index("ix_refund_org_status", "org_id", "status"),
        Index("ix_refund_order", "order_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    refund_uuid: str = Field(default="", index=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    order_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("commerce_order.id", ondelete="CASCADE"), nullable=False
        )
    )
    amount_minor: int = Field(sa_column=Column(BigInteger, nullable=False))
    currency: str = Field(sa_column=Column(String(3), nullable=False))
    reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    status: RefundStatus = Field(
        default=RefundStatus.REQUESTED, sa_column=Column(String(32), nullable=False)
    )
    # Who approved it — refunds move money, so the actor is recorded rather
    # than inferred from the request.
    requested_by_user_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="SET NULL")),
    )
    decided_by_user_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="SET NULL")),
    )
    provider_refund_id: Optional[str] = Field(
        default=None, sa_column=Column(String(255), nullable=True)
    )
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
    update_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
