'use client'

import React, { useState } from 'react'
import { Banknote, Loader2, TriangleAlert } from 'lucide-react'

import { formatMinorUnits } from '@/lib/format'
import {
  payoutRequestError,
  type CreatorBalance,
} from '@services/commerce/earnings'
import { useCreatorBalance, useRequestPayout } from '@/hooks/queries/useEarnings'

/**
 * Creator earnings and payout request.
 *
 * Reads the commerce endpoints built in this repository, so it works in OSS mode.
 * The legacy payments dashboard is blocked because it calls the absent Enterprise
 * payments API; this page deliberately does not share any of that code.
 *
 * Amounts arrive as integer minor units and are only ever divided at render time
 * by formatMinorUnits. Nothing here does arithmetic in rupees.
 */

const CURRENCY = 'INR'

function Figure({
  label,
  amountMinor,
  currency,
  emphasis = false,
  hint,
}: {
  label: string
  amountMinor: number
  currency: string
  emphasis?: boolean
  hint?: string
}) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
        {label}
      </p>
      <p
        className={
          emphasis
            ? 'mt-1 text-2xl font-bold tabular-nums text-slate-900'
            : 'mt-1 text-xl font-semibold tabular-nums text-slate-700'
        }
      >
        {formatMinorUnits(amountMinor, currency)}
      </p>
      {hint && <p className="mt-1 text-xs text-slate-400">{hint}</p>}
    </div>
  )
}

export default function EarningsPage({ orgId }: { orgId?: number }) {
  const balanceQuery = useCreatorBalance(orgId, CURRENCY)
  const requestPayoutMutation = useRequestPayout(orgId)
  const [amountRupees, setAmountRupees] = useState('')
  const [serverMessage, setServerMessage] = useState<string | null>(null)

  const balance = balanceQuery.data as CreatorBalance | undefined

  // The input is in rupees for the human; convert once, here, to the integer
  // minor units the API expects. Math.round guards against float drift from
  // parseFloat — 12.10 * 100 is 1209.9999... in binary floating point.
  const parsed = Number.parseFloat(amountRupees)
  const amountMinor = Number.isFinite(parsed) ? Math.round(parsed * 100) : Number.NaN

  const validationError = amountRupees.trim()
    ? payoutRequestError(amountMinor, balance ?? null)
    : null

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setServerMessage(null)
    if (validationError || !Number.isFinite(amountMinor)) return

    const result = await requestPayoutMutation.mutateAsync({
      amountMinor,
      currency: CURRENCY,
    })
    // Surface the server's own reason rather than a generic failure: it
    // distinguishes "payouts not enabled" from "below minimum" from "exceeds
    // balance", all of which are 400s the creator can act on differently.
    if (result?.success) {
      setServerMessage('Payout requested. It now awaits approval.')
      setAmountRupees('')
    } else {
      setServerMessage(
        result?.data?.detail ?? 'The payout request could not be completed.'
      )
    }
  }

  if (balanceQuery.isError) {
    return (
      <div
        role="alert"
        className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
      >
        <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
        <div>
          <p className="font-semibold">Earnings could not be loaded.</p>
          <p className="mt-1">
            Your balance is unavailable right now, so payout requests are
            disabled. This does not affect any earnings already recorded.
          </p>
        </div>
      </div>
    )
  }

  if (balanceQuery.isLoading || !balance) {
    return (
      <div aria-busy="true" className="space-y-3">
        <div className="h-24 animate-pulse rounded-lg bg-slate-100" />
        <div className="h-32 animate-pulse rounded-lg bg-slate-100" />
      </div>
    )
  }

  const reservedMinor = Math.max(
    0,
    balance.accrued_minor - balance.available_minor
  )

  return (
    <div className="space-y-6">
      <section aria-labelledby="earnings-balance-heading">
        <h2
          id="earnings-balance-heading"
          className="mb-3 text-sm font-semibold text-slate-900"
        >
          Your balance
        </h2>
        <div className="grid gap-3 sm:grid-cols-3">
          <Figure
            label="Available"
            amountMinor={balance.available_minor}
            currency={balance.currency}
            emphasis
            hint="Ready to withdraw"
          />
          <Figure
            label="Accrued"
            amountMinor={balance.accrued_minor}
            currency={balance.currency}
            hint="Total earned to date"
          />
          <Figure
            label="Reserved"
            amountMinor={reservedMinor}
            currency={balance.currency}
            hint="Held by payouts in flight"
          />
        </div>
        {reservedMinor > 0 && (
          <p className="mt-2 text-xs text-slate-500">
            Available excludes payouts already requested or being processed, so
            the same balance cannot be withdrawn twice.
          </p>
        )}
      </section>

      <section aria-labelledby="earnings-payout-heading">
        <h2
          id="earnings-payout-heading"
          className="mb-3 text-sm font-semibold text-slate-900"
        >
          Request a payout
        </h2>
        <form
          onSubmit={submit}
          className="rounded-lg border border-slate-200 bg-white p-4"
        >
          <label
            htmlFor="payout-amount"
            className="block text-xs font-semibold text-slate-600"
          >
            Amount ({balance.currency})
          </label>
          <div className="mt-1.5 flex flex-wrap items-start gap-2">
            <div>
              <input
                id="payout-amount"
                type="number"
                inputMode="decimal"
                min="0"
                step="0.01"
                value={amountRupees}
                onChange={(e) => setAmountRupees(e.target.value)}
                aria-invalid={validationError !== null}
                aria-describedby={
                  validationError ? 'payout-amount-error' : undefined
                }
                className="w-40 rounded-md border border-slate-300 px-3 py-2 text-sm tabular-nums focus:border-primary focus:outline-none"
                placeholder="0.00"
              />
            </div>
            <button
              type="submit"
              disabled={
                validationError !== null ||
                !amountRupees.trim() ||
                requestPayoutMutation.isPending
              }
              className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {requestPayoutMutation.isPending ? (
                <Loader2 size={14} className="animate-spin" aria-hidden="true" />
              ) : (
                <Banknote size={14} aria-hidden="true" />
              )}
              Request payout
            </button>
          </div>

          {validationError && (
            <p
              id="payout-amount-error"
              role="alert"
              className="mt-2 text-xs font-medium text-red-600"
            >
              {validationError}
            </p>
          )}
          {serverMessage && (
            <p role="status" className="mt-2 text-xs text-slate-600">
              {serverMessage}
            </p>
          )}

          <p className="mt-3 text-xs text-slate-400">
            A payout must be approved by someone other than the requester before
            it is sent.
          </p>
        </form>
      </section>
    </div>
  )
}
