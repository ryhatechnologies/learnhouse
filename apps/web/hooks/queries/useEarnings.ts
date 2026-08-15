'use client'

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useLHSession } from '@components/Contexts/LHSessionContext'
import { queryKeys } from '@lib/query/keys'
import {
  approvePayout,
  getCreatorBalance,
  requestPayout,
} from '@services/commerce/earnings'

/**
 * Creator earnings and payout queries.
 *
 * These call the commerce endpoints built in this repository
 * (/orgs/{id}/earnings/*), NOT the absent Enterprise payments API. That is why
 * they work in OSS mode while the legacy payments dashboard does not.
 */

function useAccessToken(): string | undefined {
  const session = useLHSession() as any
  return session?.data?.tokens?.access_token as string | undefined
}

export function useCreatorBalance(orgId?: number, currency: string = 'INR') {
  const accessToken = useAccessToken()

  return useQuery({
    queryKey: queryKeys.earnings.balance(orgId ?? 0, currency),
    queryFn: () => getCreatorBalance(orgId!, currency, null, accessToken),
    // Requires a session: the endpoint scopes the balance to the acting user, so
    // there is nothing to fetch for an anonymous caller.
    enabled: !!orgId && !!accessToken,
    // Shorter than the 30s used elsewhere. This is money the creator is about to
    // act on, and a stale figure invites a payout request the server will reject.
    staleTime: 10_000,
  })
}

/**
 * Invalidate the balance after any payout write.
 *
 * Prefix match rather than one currency key: a write changes what is available
 * regardless of which currency view happens to be mounted.
 */
function useInvalidateEarnings(orgId?: number) {
  const queryClient = useQueryClient()
  return () => {
    if (!orgId) return
    queryClient.invalidateQueries({ queryKey: ['earnings', orgId] })
  }
}

export function useRequestPayout(orgId?: number) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateEarnings(orgId)

  return useMutation({
    mutationFn: (input: { amountMinor: number; currency?: string }) =>
      requestPayout(
        orgId!,
        input.amountMinor,
        input.currency ?? 'INR',
        accessToken
      ),
    // Always invalidate, including on a rejected request: the server may have
    // refused precisely because the cached balance was out of date.
    onSettled: invalidate,
  })
}

export function useApprovePayout(orgId?: number) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateEarnings(orgId)

  return useMutation({
    mutationFn: (payoutUuid: string) =>
      approvePayout(orgId!, payoutUuid, accessToken),
    onSettled: invalidate,
  })
}
