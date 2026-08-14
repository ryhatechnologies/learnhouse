"""
Double-entry ledger writes.

Every posting goes through `post_transaction`, which refuses to write unless the
signed entry amounts sum to exactly zero. That single check is what keeps the
books auditable: it makes an unbalanced write impossible rather than merely
unlikely, so a bug in a caller surfaces as a rejected transaction instead of a
silently corrupted balance discovered months later.

Entries are append-only. Corrections are made by posting a reversing
transaction, never by updating or deleting an existing row.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Sequence
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.db.commerce.ledger import (
    LedgerAccount,
    LedgerEntry,
    LedgerTransaction,
    LedgerTransactionKind,
)


@dataclass(frozen=True)
class EntryDraft:
    """One side of a posting. `amount_minor` is signed."""

    account: LedgerAccount
    amount_minor: int
    creator_user_id: Optional[int] = None
    meta: Optional[dict] = None


class LedgerImbalanceError(Exception):
    """
    Raised when a proposed transaction's entries do not sum to zero.

    Deliberately not an HTTPException: an imbalance is a programming error in a
    caller, not a client mistake, and it must not be reported to an end user as
    a 4xx.
    """


async def post_transaction(
    *,
    org_id: int,
    kind: LedgerTransactionKind,
    dedupe_key: str,
    currency: str,
    entries: Sequence[EntryDraft],
    db_session: AsyncSession,
    order_id: Optional[int] = None,
    payout_id: Optional[int] = None,
    reverses_transaction_id: Optional[int] = None,
    memo: Optional[str] = None,
) -> LedgerTransaction:
    """
    Post a balanced transaction, or return the existing one for `dedupe_key`.

    The dedupe check makes posting idempotent: replaying the same economic event
    (a webhook delivered twice, a retried request) returns the original
    transaction rather than double-counting the money. The caller must pass a
    key derived from the event itself, not from the current time.

    Does not commit. The caller owns the transaction boundary so the ledger
    write and the state change that justifies it succeed or fail together.
    """
    if not entries:
        raise LedgerImbalanceError("a transaction must have at least one entry")

    total = sum(entry.amount_minor for entry in entries)
    if total != 0:
        raise LedgerImbalanceError(
            f"entries must sum to zero, got {total} for dedupe_key={dedupe_key!r}"
        )

    existing = (
        await db_session.execute(
            select(LedgerTransaction).where(
                LedgerTransaction.org_id == org_id,
                LedgerTransaction.dedupe_key == dedupe_key,
            )
        )
    ).scalars().first()
    if existing is not None:
        return existing

    transaction = LedgerTransaction(
        transaction_uuid=f"ledger_txn_{uuid4()}",
        org_id=org_id,
        kind=kind,
        dedupe_key=dedupe_key,
        currency=currency,
        order_id=order_id,
        payout_id=payout_id,
        reverses_transaction_id=reverses_transaction_id,
        memo=memo,
        creation_date=datetime.utcnow(),
    )
    db_session.add(transaction)
    # Needed to obtain the generated id for the entry foreign keys.
    await db_session.flush()

    for draft in entries:
        db_session.add(
            LedgerEntry(
                org_id=org_id,
                transaction_id=transaction.id,  # type: ignore[arg-type]
                account=draft.account,
                amount_minor=draft.amount_minor,
                currency=currency,
                creator_user_id=draft.creator_user_id,
                meta=draft.meta or {},
                creation_date=datetime.utcnow(),
            )
        )
    await db_session.flush()
    return transaction


async def creator_balance_minor(
    *,
    org_id: int,
    creator_user_id: int,
    db_session: AsyncSession,
) -> int:
    """
    A creator's available balance, derived by summing their ledger entries.

    Deliberately computed rather than stored. A cached balance column can drift
    out of agreement with the entries that produced it — and when it does, there
    is no way to tell which one is right. Summing is the single source of truth.

    The aggregate runs in SQL rather than loading rows into Python, so this stays
    O(1) round trips as history grows.
    """
    result = await db_session.execute(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
            LedgerEntry.org_id == org_id,
            LedgerEntry.creator_user_id == creator_user_id,
            LedgerEntry.account == LedgerAccount.CREATOR_PAYABLE,
        )
    )
    return int(result.scalar() or 0)


async def account_balance_minor(
    *,
    org_id: int,
    account: LedgerAccount,
    db_session: AsyncSession,
) -> int:
    """Summed balance of one account for one organisation."""
    result = await db_session.execute(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
            LedgerEntry.org_id == org_id,
            LedgerEntry.account == account,
        )
    )
    return int(result.scalar() or 0)


async def assert_org_ledger_balanced(
    *, org_id: int, db_session: AsyncSession
) -> None:
    """
    Verify every account of an organisation sums to zero overall.

    Intended for reconciliation jobs and tests. If this ever fails in
    production it means entries were written outside `post_transaction`, and the
    books cannot be trusted until the source is found — hence a hard 500 rather
    than a warning.
    """
    result = await db_session.execute(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
            LedgerEntry.org_id == org_id
        )
    )
    total = int(result.scalar() or 0)
    if total != 0:
        raise HTTPException(
            status_code=500,
            detail=f"Ledger imbalance detected for org {org_id}: {total} minor units",
        )
