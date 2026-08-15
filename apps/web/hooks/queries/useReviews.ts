'use client'

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useLHSession } from '@components/Contexts/LHSessionContext'
import { queryKeys } from '@lib/query/keys'
import {
  createCourseReview,
  deleteCourseReview,
  getCourseRatingSummary,
  getCourseReviews,
  moderateReview,
  reportReview,
  respondToReview,
  toggleReviewHelpful,
  updateCourseReview,
  type ReviewStatus,
} from '@services/reviews/reviews'

/**
 * Review and rating queries.
 *
 * Both reads are enabled for anonymous callers: ratings render on public course
 * pages, and the API returns the visible-only projection without a token. Gating
 * these on a session would blank the rating for exactly the visitors it is meant
 * to persuade.
 */

function useAccessToken(): string | undefined {
  const session = useLHSession() as any
  return session?.data?.tokens?.access_token as string | undefined
}

export function useCourseReviews(courseUuid?: string, page: number = 1) {
  const accessToken = useAccessToken()

  return useQuery({
    queryKey: queryKeys.reviews.list(courseUuid ?? '', page),
    queryFn: () => getCourseReviews(courseUuid!, page, 10, null, accessToken),
    enabled: !!courseUuid,
    staleTime: 30_000,
  })
}

export function useCourseRatingSummary(courseUuid?: string) {
  const accessToken = useAccessToken()

  return useQuery({
    queryKey: queryKeys.reviews.summary(courseUuid ?? ''),
    queryFn: () => getCourseRatingSummary(courseUuid!, null, accessToken),
    enabled: !!courseUuid,
    staleTime: 30_000,
  })
}

/**
 * Invalidate every cached view of a course's reviews.
 *
 * Uses a prefix match rather than invalidating one page, because a write shifts
 * items across page boundaries and always changes the summary. Invalidating only
 * the current page would leave a stale average on screen — the number users
 * actually look at.
 */
function useInvalidateReviews(courseUuid?: string) {
  const queryClient = useQueryClient()
  return () => {
    if (!courseUuid) return
    queryClient.invalidateQueries({ queryKey: ['reviews', courseUuid] })
  }
}

export function useCreateReview(courseUuid?: string) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateReviews(courseUuid)

  return useMutation({
    mutationFn: (input: { rating: number; body: string | null }) =>
      createCourseReview(courseUuid!, input.rating, input.body, accessToken),
    onSuccess: invalidate,
  })
}

export function useUpdateReview(courseUuid?: string) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateReviews(courseUuid)

  return useMutation({
    mutationFn: (input: {
      reviewUuid: string
      rating?: number
      body?: string | null
    }) =>
      updateCourseReview(
        input.reviewUuid,
        { rating: input.rating, body: input.body },
        accessToken
      ),
    onSuccess: invalidate,
  })
}

export function useDeleteReview(courseUuid?: string) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateReviews(courseUuid)

  return useMutation({
    mutationFn: (reviewUuid: string) =>
      deleteCourseReview(reviewUuid, accessToken),
    onSuccess: invalidate,
  })
}

export function useRespondToReview(courseUuid?: string) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateReviews(courseUuid)

  return useMutation({
    mutationFn: (input: { reviewUuid: string; response: string }) =>
      respondToReview(input.reviewUuid, input.response, accessToken),
    onSuccess: invalidate,
  })
}

export function useToggleHelpful(courseUuid?: string) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateReviews(courseUuid)

  return useMutation({
    mutationFn: (reviewUuid: string) =>
      toggleReviewHelpful(reviewUuid, accessToken),
    onSuccess: invalidate,
  })
}

export function useReportReview() {
  const accessToken = useAccessToken()

  // No invalidation: reporting does not change what the reporter sees, and
  // refetching here would make the review appear to vanish before a moderator
  // has actually acted on it.
  return useMutation({
    mutationFn: (reviewUuid: string) => reportReview(reviewUuid, accessToken),
  })
}

export function useModerateReview(courseUuid?: string) {
  const accessToken = useAccessToken()
  const invalidate = useInvalidateReviews(courseUuid)

  return useMutation({
    mutationFn: (input: { reviewUuid: string; status: ReviewStatus }) =>
      moderateReview(input.reviewUuid, input.status, accessToken),
    onSuccess: invalidate,
  })
}
