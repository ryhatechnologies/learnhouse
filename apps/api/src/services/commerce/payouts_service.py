"""
Creator payouts.

Two controls matter here, and both exist because the obvious implementation is
exploitable:

1. **Balance is re-checked at approval, not just at request.** A creator's
   available balance can fall between requesting and approving — a refund
   lands, or a chargeback reverses a sale. Approving against the balance
   observed at request time would pay out money the platform no longer holds.

2. **Maker-checker.** The requester and the approver must be different users.
   Without that, a single compromised or malicious creator account with approval
   rights can drain the float.

A payout posts to the ledger only when it is actually PAID. An approved-but-unpaid
payout has moved no money, so posting at approval would misstate the books for
as long as the transfer is in flight.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import uuid4

from fastapi import HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.db.commerce.ledger import (
    CreatorPayoutAccount,
    LedgerAccount,
    LedgerTransactionKind,
    Payout,
    PayoutStatus,
)
from src.services.commerce.ledger_service import (
    EntryDraft,
    creator_balance_minor,
    post_transaction,
)

# A creator's payable balance is stored as negative entries (a liability the
# platform owes), so the amount available to withdraw is the negation of the
# summed balance.
def _available_from_balance(balance_minor: int) -> int:
    return -balance_minor if balance_minor < 0 else 0


async def get_available_balance_minor(
    *, org_id: int, creator_user_id: int, db_session: AsyncSession
) -> int:
    """
    Withdrawable balance, net of payouts already requested or in flight.

    Pending and processing payouts are subtracted so a creator cannot request
    the same balance twice before the first transfer settles.
    """
    balance = await creator_balance_minor(
        org_id=org_id, creator_user_id=creator_user_id, db_session=db_session
    )
    accrued = _available_from_balance(balance)

    in_flight = (
        await db_session.execute(
            select(Payout).where(
                Payout.org_id == org_id,
                Payout.creator_user_id == creator_user_id,
                Payout.status.in_(  # type: ignore[attr-defined]
                    [
                        PayoutStatus.REQUESTED,
                        PayoutStatus.APPROVED,
                        PayoutStatus.PROCESSING,
                    ]
                ),
            )
        )
    ).scalars().all()
    reserved = sum(p.amount_minor for p in in_flight)
    return max(0, accrued - reserved)


async def request_payout(
    *,
    org_id: int,
    creator_user_id: int,
    amount_minor: int,
    currency: str,
    requested_by_user_id: int,
    db_session: AsyncSession,
) -> Payout:
    """
    Open a payout request against a creator's available balance.

    Requires an enabled payout account: without a destination configured there
    is nowhere to send the money, and discovering that at transfer time leaves
    the payout stuck in PROCESSING.
    """
    if amount_minor <= 0:
        raise HTTPException(status_code=400, detail="Payout amount must be positive")

    account = (
        await db_session.execute(
            select(CreatorPayoutAccount).where(
                CreatorPayoutAccount.org_id == org_id,
                CreatorPayoutAccount.user_id == creator_user_id,
            )
        )
    ).scalars().first()
    if account is None or not account.payouts_enabled:
        raise HTTPException(
            status_code=400, detail="Payouts are not enabled for this creator"
        )
    if amount_minor < account.minimum_payout_minor:
        raise HTTPException(
            status_code=400,
            detail=(
                "Amount is below the minimum payout of "
                f"{account.minimum_payout_minor} minor units"
            ),
        )

    available = await get_available_balance_minor(
        org_id=org_id, creator_user_id=creator_user_id, db_session=db_session
    )
    if amount_minor > available:
        raise HTTPException(
            status_code=400,
            detail=f"Amount exceeds available balance ({available} minor units)",
        )

    payout = Payout(
        payout_uuid=f"payout_{uuid4()}",
        org_id=org_id,
        creator_user_id=creator_user_id,
        amount_minor=amount_minor,
        currency=currency,
        status=PayoutStatus.REQUESTED,
        requested_by_user_id=requested_by_user_id,
        creation_date=datetime.utcnow(),
        update_date=datetime.utcnow(),
    )
    db_session.add(payout)
    await db_session.commit()
    await db_session.refresh(payout)
    return payout


async def approve_payout(
    *,
    payout: Payout,
    approver_user_id: int,
    db_session: AsyncSession,
) -> Payout:
    """
    Approve a requested payout.

    Enforces maker-checker and re-verifies the balance, because the balance at
    approval time is the only one that matters — the request may be hours old.
    """
    if payout.status != PayoutStatus.REQUESTED:
        raise HTTPException(
            status_code=409,
            detail=f"Only a requested payout can be approved, got {payout.status}",
        )
    if payout.requested_by_user_id == approver_user_id:
        raise HTTPException(
            status_code=403,
            detail="A payout must be approved by someone other than the requester",
        )

    # Re-check against everything except this payout, which is already reserved.
    balance = await creator_balance_minor(
        org_id=payout.org_id,
        creator_user_id=payout.creator_user_id,
        db_session=db_session,
    )
    accrued = _available_from_balance(balance)
    others = (
        await db_session.execute(
            select(Payout).where(
                Payout.org_id == payout.org_id,
                Payout.creator_user_id == payout.creator_user_id,
                Payout.id != payout.id,
                Payout.status.in_(  # type: ignore[attr-defined]
                    [
                        PayoutStatus.REQUESTED,
                        PayoutStatus.APPROVED,
                        PayoutStatus.PROCESSING,
                        PayoutStatus.PAID,
                    ]
                ),
            )
        )
    ).scalars().all()
    committed = sum(p.amount_minor for p in others)
    if payout.amount_minor > accrued - committed:
        raise HTTPException(
            status_code=409,
            detail=(
                "Creator balance no longer covers this payout; "
                "it may have been reduced by a refund"
            ),
        )

    payout.status = PayoutStatus.APPROVED
    payout.approved_by_user_id = approver_user_id
    payout.update_date = datetime.utcnow()
    db_session.add(payout)
    await db_session.commit()
    await db_session.refresh(payout)
    return payout


async def mark_payout_paid(
    *,
    payout: Payout,
    db_session: AsyncSession,
    provider_payout_id: Optional[str] = None,
) -> Payout:
    """
    Settle an approved payout and post it to the ledger.

    Posting happens here rather than at approval because this is the point where
    money actually leaves. Idempotent on the payout uuid, so a repeated provider
    callback cannot debit the creator's payable twice.
    """
    if payout.status == PayoutStatus.PAID:
        return payout
    if payout.status not in (PayoutStatus.APPROVED, PayoutStatus.PROCESSING):
        raise HTTPException(
            status_code=409,
            detail=f"Only an approved payout can be paid, got {payout.status}",
        )

    # Clearing the liability: debit CREATOR_PAYABLE, credit CASH. Sums to zero.
    entries = [
        EntryDraft(
            account=LedgerAccount.CREATOR_PAYABLE,
            amount_minor=payout.amount_minor,
            creator_user_id=payout.creator_user_id,
        ),
        EntryDraft(account=LedgerAccount.CASH, amount_minor=-payout.amount_minor),
    ]
    await post_transaction(
        org_id=payout.org_id,
        kind=LedgerTransactionKind.PAYOUT,
        dedupe_key=f"payout:{payout.payout_uuid}",
        currency=payout.currency,
        entries=entries,
        payout_id=payout.id,
        db_session=db_session,
        memo=f"Payout to creator {payout.creator_user_id}",
    )

    payout.status = PayoutStatus.PAID
    payout.update_date = datetime.utcnow()
    if provider_payout_id:
        payout.provider_payout_id = provider_payout_id
    db_session.add(payout)
    await db_session.commit()
    await db_session.refresh(payout)
    return payout


async def mark_payout_failed(
    *, payout: Payout, reason: str, db_session: AsyncSession
) -> Payout:
    """
    Record a failed transfer.

    No ledger posting: a failed payout moved no money, so the creator's balance
    correctly remains payable and the amount becomes available again once the
    payout leaves the in-flight set.
    """
    if payout.status == PayoutStatus.PAID:
        raise HTTPException(
            status_code=409, detail="A paid payout cannot be marked failed"
        )
    payout.status = PayoutStatus.FAILED
    payout.failure_reason = reason
    payout.update_date = datetime.utcnow()
    db_session.add(payout)
    await db_session.commit()
    await db_session.refresh(payout)
    return payout
