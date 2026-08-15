import { getAPIUrl } from '@services/config/config'
import {
  RequestBodyWithAuthHeader,
  errorHandling,
  getResponseMetadata,
} from '@services/utils/ts/requests'

/**
 * Course review and rating client.
 *
 * Types mirror the backend projections in apps/api/src/db/reviews/reviews.py.
 * `CourseReviewPublic` deliberately has no user_id, org_id or email: the API
 * omits them because reviews render on public course pages, and adding them here
 * would invite a component to expect data the server will never send.
 */

export const REVIEW_STATUSES = ['visible', 'under_review', 'removed'] as const
export type ReviewStatus = (typeof REVIEW_STATUSES)[number]

export const MIN_RATING = 1
export const MAX_RATING = 5

export interface CourseReviewPublic {
  review_uuid: string
  rating: number
  body: string | null
  status: ReviewStatus
  verified_purchase: boolean
  creator_response: string | null
  creator_response_at: string | null
  helpful_count: number
  creation_date: string
  update_date: string
  author_user_uuid: string
  author_username: string
  author_first_name: string
  author_last_name: string
  author_avatar_image: string | null
  /** null for anonymous callers — distinct from false ("seen, not voted"). */
  voted_helpful: boolean | null
}

export interface RatingDistribution {
  one: number
  two: number
  three: number
  four: number
  five: number
}

export interface RatingSummary {
  course_uuid: string
  /**
   * null when a course has no visible reviews. Deliberately not 0: rendering a
   * zero would misrepresent "unrated" as "rated zero stars".
   */
  average_rating: number | null
  total_reviews: number
  distribution: RatingDistribution
}

export interface CourseReviewListResult {
  reviews: CourseReviewPublic[]
  total: number
  page: number
  limit: number
}

/** Server caps limit at 50; mirrored so the UI cannot send a rejected request. */
export const MAX_REVIEW_PAGE_SIZE = 50

export async function getCourseReviews(
  course_uuid: string,
  page: number = 1,
  limit: number = 10,
  next: any = null,
  access_token?: string
) {
  const safeLimit = Math.min(Math.max(1, limit), MAX_REVIEW_PAGE_SIZE)
  const safePage = Math.max(1, page)
  const result = await fetch(
    `${getAPIUrl()}reviews/course/${course_uuid}?page=${safePage}&limit=${safeLimit}`,
    RequestBodyWithAuthHeader('GET', null, next, access_token)
  )
  return await errorHandling(result)
}

export async function getCourseRatingSummary(
  course_uuid: string,
  next: any = null,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/course/${course_uuid}/summary`,
    RequestBodyWithAuthHeader('GET', null, next, access_token)
  )
  return await errorHandling(result)
}

export async function createCourseReview(
  course_uuid: string,
  rating: number,
  body: string | null,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/course/${course_uuid}`,
    RequestBodyWithAuthHeader('POST', { rating, body }, null, access_token)
  )
  // getResponseMetadata rather than errorHandling: the caller needs the status
  // to distinguish 403 (not enrolled) from 400 (already reviewed) and show the
  // right message instead of a generic failure.
  return await getResponseMetadata(result)
}

export async function updateCourseReview(
  review_uuid: string,
  updates: { rating?: number; body?: string | null },
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/${review_uuid}`,
    RequestBodyWithAuthHeader('PUT', updates, null, access_token)
  )
  return await getResponseMetadata(result)
}

export async function deleteCourseReview(
  review_uuid: string,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/${review_uuid}`,
    RequestBodyWithAuthHeader('DELETE', null, null, access_token)
  )
  return await getResponseMetadata(result)
}

export async function respondToReview(
  review_uuid: string,
  creator_response: string,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/${review_uuid}/response`,
    RequestBodyWithAuthHeader('PUT', { creator_response }, null, access_token)
  )
  return await getResponseMetadata(result)
}

/** Toggles: calling again removes the vote. */
export async function toggleReviewHelpful(
  review_uuid: string,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/${review_uuid}/helpful`,
    RequestBodyWithAuthHeader('POST', null, null, access_token)
  )
  return await getResponseMetadata(result)
}

export async function reportReview(
  review_uuid: string,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/${review_uuid}/report`,
    RequestBodyWithAuthHeader('POST', null, null, access_token)
  )
  return await getResponseMetadata(result)
}

export async function moderateReview(
  review_uuid: string,
  status: ReviewStatus,
  access_token?: string
) {
  const result = await fetch(
    `${getAPIUrl()}reviews/${review_uuid}/moderate`,
    RequestBodyWithAuthHeader('PUT', { status }, null, access_token)
  )
  return await getResponseMetadata(result)
}

/**
 * Format an average for display, or null when there is nothing to show.
 *
 * Returns null rather than "0.0" for an unrated course so callers must handle
 * the unrated case explicitly instead of printing a misleading zero.
 */
export function formatAverageRating(average: number | null): string | null {
  if (average === null || Number.isNaN(average)) return null
  return average.toFixed(1)
}

/**
 * Percentage of reviews at each star level, for a distribution bar.
 *
 * Guards against division by zero: a course with no reviews yields all zeroes
 * rather than NaN, which would render as "NaN%".
 */
export function distributionPercentages(
  distribution: RatingDistribution,
  total: number
): Record<keyof RatingDistribution, number> {
  if (!total || total <= 0) {
    return { one: 0, two: 0, three: 0, four: 0, five: 0 }
  }
  const pct = (n: number) => Math.round((n / total) * 100)
  return {
    one: pct(distribution.one),
    two: pct(distribution.two),
    three: pct(distribution.three),
    four: pct(distribution.four),
    five: pct(distribution.five),
  }
}
