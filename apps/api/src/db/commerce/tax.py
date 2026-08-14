"""
Tax rules and coupons.

Tax rates are stored in basis points (`rate_bps`, 10000 = 100%) rather than as a
float percentage, so an 18% GST rate is exactly 1800 and multiplying it against
an integer minor-unit amount stays exact.

Rules are configurable per organisation and country rather than hardcoded,
because rates change by jurisdiction and over time, and an order must keep
reproducing the rate that applied on the day it was charged (the order snapshots
`tax_rate_bps` for exactly this reason).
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
    String,
    Text,
    UniqueConstraint,
)
from sqlmodel import Field, SQLModel


class DiscountType(str, Enum):
    PERCENT = "PERCENT"
    FIXED = "FIXED"


class TaxRule(SQLModel, table=True):
    """
    A tax rate for one organisation in one country.

    `effective_from` / `effective_to` make rate changes historical rather than
    destructive: a rate change inserts a new row instead of editing the old one,
    so a refund issued next year can still find the rate that applied at the
    time of sale.
    """

    __tablename__ = "commerce_tax_rule"
    __table_args__ = (
        Index("ix_tax_rule_org_country", "org_id", "country"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    # ISO 3166-1 alpha-2, or NULL for the organisation's default fallback rule.
    country: Optional[str] = Field(
        default=None, sa_column=Column(String(2), nullable=True)
    )
    name: str = Field(sa_column=Column(String(120), nullable=False))
    rate_bps: int = Field(sa_column=Column(Integer, nullable=False))
    # True when the advertised price already contains the tax (the norm for
    # consumer pricing in India), False when tax is added at checkout.
    inclusive: bool = Field(default=True)
    effective_from: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
    effective_to: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime, nullable=True)
    )
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class Coupon(SQLModel, table=True):
    """
    A discount code.

    `redeemed_count` is incremented under a row lock by the service, never by a
    read-then-write in Python, so a limited coupon cannot be over-redeemed by
    concurrent checkouts.
    """

    __tablename__ = "commerce_coupon"
    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_coupon_org_code"),
        Index("ix_coupon_org_active", "org_id", "active"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    coupon_uuid: str = Field(default="", index=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    code: str = Field(sa_column=Column(String(64), nullable=False))
    discount_type: DiscountType = Field(sa_column=Column(String(16), nullable=False))
    # For PERCENT this is basis points (2000 = 20%); for FIXED it is minor units.
    discount_value: int = Field(sa_column=Column(BigInteger, nullable=False))
    currency: Optional[str] = Field(
        default=None, sa_column=Column(String(3), nullable=True)
    )
    # NULL means unlimited redemptions.
    max_redemptions: Optional[int] = Field(
        default=None, sa_column=Column(Integer, nullable=True)
    )
    redeemed_count: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    # NULL scopes the coupon to the whole catalogue rather than one course.
    course_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("course.id", ondelete="CASCADE"), nullable=True
        ),
    )
    active: bool = Field(default=True)
    starts_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime, nullable=True)
    )
    expires_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime, nullable=True)
    )
    notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
    update_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class CouponRedemption(SQLModel, table=True):
    """
    One use of a coupon by one user.

    Unique on (coupon, user) so a per-user single-use coupon is enforced by the
    database rather than by an application check that races.
    """

    __tablename__ = "commerce_coupon_redemption"
    __table_args__ = (
        UniqueConstraint("coupon_id", "user_id", name="uq_coupon_redemption_user"),
        Index("ix_coupon_redemption_order", "order_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    coupon_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("commerce_coupon.id", ondelete="CASCADE"), nullable=False
        )
    )
    user_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False
        )
    )
    order_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("commerce_order.id", ondelete="SET NULL"), nullable=True
        ),
    )
    discount_minor: int = Field(sa_column=Column(BigInteger, nullable=False))
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
