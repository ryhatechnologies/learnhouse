import { getAPIUrl } from '@services/config/config'
import {
  RequestBodyWithAuthHeader,
  errorHandling,
  getResponseMetadata,
} from '@services/utils/ts/requests'

/**
 * Creator earnings and payouts client.
 *
 * Every amount here is an integer count of the currency's minor unit (paise for
 * INR), matching the API. Nothing in this file divides by 100 — that happens
 * only at render time via formatMinorUnits, so an amount can never be halved
 * twice or fed back into arithmetic in major units.
 */

export const PAYOUT_STATUSES = [
  'REQUESTED',
  'APPROVED',
  'PROCESSING',
  'PAID',
  'FAILED',
  'CANCELLED',
] as const
export type PayoutStatus = (typeof PAYOUT_STATUSES)[number]

export interface CreatorBalance {
  /**
   * What can be withdrawn right now. Already excludes payouts that are
   * requested or in flight, so the UI must not subtract them again.
   */
  available_minor: number
  /** Total accrued, including amounts reserved by pending payouts. */
  accrued_minor: number
  currency: string
}

export interface Payout {
  payout_uuid: string
  creator_user_id: number
  amount_minor: number
  currency: string
  status: PayoutStatus
}

export async function getCreatorBalance(
  org_id: number,
  currency: string = 'INR',
  next: any = null,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}orgs/${org_id}/earnings/balance?currency=${encodeURIComponent(currency)}`,
    RequestBodyWithAuthHeader('GET', null, next, access_token)
  )
  return await errorHandling(result)
}

export async function requestPayout(
  org_id: number,
  amount_minor: number,
  currency: string = 'INR',
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}orgs/${org_id}/earnings/payouts`,
    RequestBodyWithAuthHeader(
      'POST',
      { amount_minor, currency },
      null,
      access_token
    )
  )
  // getResponseMetadata, not errorHandling: the caller needs the status to tell
  // "payouts not enabled" and "below minimum" (both 400) apart from a genuine
  // failure, and to show the server's reason rather than a generic error.
  return await getResponseMetadata(result)
}

export async function approvePayout(
  org_id: number,
  payout_uuid: string,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}orgs/${org_id}/earnings/payouts/${payout_uuid}/approve`,
    RequestBodyWithAuthHeader('POST', null, null, access_token)
  )
  return await getResponseMetadata(result)
}

/**
 * Whether a payout is still counted against the creator's available balance.
 *
 * PAID has left; FAILED and CANCELLED released their reservation. Everything
 * else is money the platform has already earmarked, which is why it cannot be
 * requested again.
 */
export function isPayoutInFlight(status: PayoutStatus): boolean {
  return status === 'REQUESTED' || status === 'APPROVED' || status === 'PROCESSING'
}

/**
 * Whether an amount can legitimately be requested.
 *
 * Mirrors the server's checks so the UI can disable the button with a reason
 * instead of firing a request that will be rejected. The server remains
 * authoritative — this is a courtesy, not a substitute.
 */
export function payoutRequestError(
  amountMinor: number,
  balance: CreatorBalance | null,
  minimumMinor: number = 0
): string | null {
  if (!Number.isInteger(amountMinor)) {
    return 'Enter a valid amount'
  }
  if (amountMinor <= 0) {
    return 'Amount must be greater than zero'
  }
  if (balance === null) {
    return 'Balance is unavailable'
  }
  if (minimumMinor > 0 && amountMinor < minimumMinor) {
    return 'Amount is below the minimum payout'
  }
  if (amountMinor > balance.available_minor) {
    return 'Amount exceeds your available balance'
  }
  return null
}
