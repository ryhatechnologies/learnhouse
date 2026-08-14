"""
Double-entry ledger and creator payouts.

Every movement of money is recorded as a `LedgerEntry` pair (or set) belonging
to one `LedgerTransaction`, where the signed `amount_minor` values of all
entries in a transaction sum to exactly zero. That invariant is what makes the
books auditable: a creator's balance is derived by summing their entries rather
than stored in a mutable column that can drift out of agreement with the orders
that produced it.

Entries are append-only. A mistake is corrected by writing a reversing
transaction, never by updating or deleting an existing entry, so history stays
reconstructable for tax and dispute purposes.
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


class LedgerAccount(str, Enum):
    """
    The accounts money moves between.

    Signed convention: a positive entry increases that account's balance, a
    negative entry decreases it. A sale credits CREATOR_PAYABLE and
    PLATFORM_REVENUE and debits CASH, so the three sum to zero.
    """

    CASH = "CASH"
    CREATOR_PAYABLE = "CREATOR_PAYABLE"
    PLATFORM_REVENUE = "PLATFORM_REVENUE"
    TAX_PAYABLE = "TAX_PAYABLE"
    REFUNDS = "REFUNDS"
    PROVIDER_FEES = "PROVIDER_FEES"


class LedgerTransactionKind(str, Enum):
    SALE = "SALE"
    REFUND = "REFUND"
    PAYOUT = "PAYOUT"
    ADJUSTMENT = "ADJUSTMENT"
    REVERSAL = "REVERSAL"


class PayoutStatus(str, Enum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    PROCESSING = "PROCESSING"
    PAID = "PAID"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class LedgerTransaction(SQLModel, table=True):
    """
    A balanced group of ledger entries.

    `dedupe_key` is unique per organisation so the same economic event — an
    order being marked paid, a payout being processed — can only ever produce
    one transaction, even if the caller retries.
    """

    __tablename__ = "commerce_ledger_transaction"
    __table_args__ = (
        UniqueConstraint("org_id", "dedupe_key", name="uq_ledger_txn_org_dedupe"),
        Index("ix_ledger_txn_org_kind", "org_id", "kind"),
        Index("ix_ledger_txn_order", "order_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    transaction_uuid: str = Field(default="", index=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    kind: LedgerTransactionKind = Field(sa_column=Column(String(32), nullable=False))
    dedupe_key: str = Field(sa_column=Column(String(160), nullable=False))
    currency: str = Field(sa_column=Column(String(3), nullable=False))

    # Nullable because adjustments and payouts are not tied to a single order.
    order_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("commerce_order.id", ondelete="SET NULL"), nullable=True
        ),
    )
    payout_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("commerce_payout.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # Set on a REVERSAL to point at what it undoes.
    reverses_transaction_id: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    memo: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class LedgerEntry(SQLModel, table=True):
    """
    One signed movement against one account. Append-only: never updated.

    There is deliberately no unique constraint on (transaction, account) — a
    single transaction may legitimately touch the same account twice (for
    example two creators sharing one order).
    """

    __tablename__ = "commerce_ledger_entry"
    __table_args__ = (
        Index("ix_ledger_entry_txn", "transaction_id"),
        Index("ix_ledger_entry_org_account", "org_id", "account"),
        # Creator balance is derived by summing this pair, so it is the hot path.
        Index("ix_ledger_entry_creator", "org_id", "creator_user_id", "account"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    transaction_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("commerce_ledger_transaction.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    account: LedgerAccount = Field(sa_column=Column(String(32), nullable=False))
    # Signed. Positive increases the account, negative decreases it. The sum
    # across one transaction must be zero.
    amount_minor: int = Field(sa_column=Column(BigInteger, nullable=False))
    currency: str = Field(sa_column=Column(String(3), nullable=False))
    # Only set for CREATOR_PAYABLE entries, so a creator's balance can be
    # summed without joining back through orders and courses.
    creator_user_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("user.id", ondelete="SET NULL"), nullable=True
        ),
    )
    meta: dict = Field(default_factory=dict, sa_column=Column(JSON))
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class Payout(SQLModel, table=True):
    """
    A payment of accrued earnings to a creator.

    The amount is validated against the creator's ledger-derived available
    balance at request time and again at approval, because balance can fall in
    between if a refund lands.
    """

    __tablename__ = "commerce_payout"
    __table_args__ = (
        Index("ix_payout_org_status", "org_id", "status"),
        Index("ix_payout_creator", "org_id", "creator_user_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    payout_uuid: str = Field(default="", index=True)
    org_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False
        )
    )
    creator_user_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False
        )
    )
    amount_minor: int = Field(sa_column=Column(BigInteger, nullable=False))
    currency: str = Field(sa_column=Column(String(3), nullable=False))
    status: PayoutStatus = Field(
        default=PayoutStatus.REQUESTED, sa_column=Column(String(32), nullable=False)
    )
    # Maker-checker: the creator requests, a different actor approves. The
    # service rejects an approval by the same user id.
    requested_by_user_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="SET NULL")),
    )
    approved_by_user_id: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="SET NULL")),
    )
    provider_payout_id: Optional[str] = Field(
        default=None, sa_column=Column(String(255), nullable=True)
    )
    failure_reason: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
    update_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )


class CreatorPayoutAccount(SQLModel, table=True):
    """
    Where a creator's money goes, plus their revenue share.

    `revenue_share_bps` is basis points (10000 = 100%) rather than a float
    percentage, so a 70/30 split is exactly 7000 and never 69.99999.
    """

    __tablename__ = "commerce_creator_payout_account"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id", name="uq_payout_account_org_user"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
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
    revenue_share_bps: int = Field(default=7000, sa_column=Column(Integer, nullable=False))
    payouts_enabled: bool = Field(default=False)
    provider_account_id: Optional[str] = Field(
        default=None, sa_column=Column(String(255), nullable=True)
    )
    # Minimum balance before a payout may be requested, to avoid per-transfer
    # fees swallowing tiny amounts.
    minimum_payout_minor: int = Field(
        default=100_000, sa_column=Column(BigInteger, nullable=False)
    )
    creation_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
    update_date: datetime = Field(
        default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False)
    )
