'use client'

import React from 'react'
import dayjs from 'dayjs'
import relativeTime from 'dayjs/plugin/relativeTime'
import { MessageSquare, ShieldCheck, ThumbsUp } from 'lucide-react'

import {
  distributionPercentages,
  formatAverageRating,
  type CourseReviewPublic,
  type RatingSummary,
} from '@services/reviews/reviews'
import {
  useCourseRatingSummary,
  useCourseReviews,
  useToggleHelpful,
} from '@/hooks/queries/useReviews'
import { StarRating } from './StarRating'

dayjs.extend(relativeTime)

/**
 * Course rating summary and review list.
 *
 * The unrated case is handled explicitly everywhere rather than falling through
 * to a zero: a course with no reviews shows "No reviews yet", never "0.0 ★",
 * which would read as a bad rating instead of an absent one. The API sends null
 * for the average for the same reason.
 */

const STAR_ROWS = [
  { key: 'five', label: 5 },
  { key: 'four', label: 4 },
  { key: 'three', label: 3 },
  { key: 'two', label: 2 },
  { key: 'one', label: 1 },
] as const

function RatingSummaryPanel({ summary }: { summary: RatingSummary }) {
  const average = formatAverageRating(summary.average_rating)
  const percentages = distributionPercentages(
    summary.distribution,
    summary.total_reviews
  )

  if (average === null || summary.total_reviews === 0) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-5">
        <p className="text-sm text-slate-500">
          No reviews yet. Learners who enrol can be the first to review this
          course.
        </p>
      </div>
    )
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex items-baseline gap-3">
        <span className="text-3xl font-bold tabular-nums text-slate-900">
          {average}
        </span>
        <StarRating rating={summary.average_rating} size={18} />
        <span className="text-sm text-slate-500">
          {summary.total_reviews}{' '}
          {summary.total_reviews === 1 ? 'review' : 'reviews'}
        </span>
      </div>

      <ul className="mt-4 space-y-1.5">
        {STAR_ROWS.map((row) => (
          <li key={row.key} className="flex items-center gap-2 text-xs">
            <span className="w-8 shrink-0 text-slate-500">{row.label} ★</span>
            <span
              className="h-2 grow overflow-hidden rounded-full bg-slate-100"
              // The bar is decorative; the count beside it carries the value.
              aria-hidden="true"
            >
              <span
                className="block h-full rounded-full bg-amber-400"
                style={{ width: `${percentages[row.key]}%` }}
              />
            </span>
            <span className="w-10 shrink-0 text-right tabular-nums text-slate-500">
              {summary.distribution[row.key]}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function ReviewCard({
  review,
  courseUuid,
  canVote,
}: {
  review: CourseReviewPublic
  courseUuid: string
  canVote: boolean
}) {
  const toggleHelpful = useToggleHelpful(courseUuid)

  const displayName =
    [review.author_first_name, review.author_last_name]
      .filter(Boolean)
      .join(' ')
      .trim() || review.author_username

  return (
    <article className="rounded-lg border border-slate-200 bg-white p-4">
      <header className="flex flex-wrap items-center gap-2">
        <StarRating rating={review.rating} size={14} />
        <span className="text-sm font-semibold text-slate-900">
          {displayName}
        </span>
        {review.verified_purchase && (
          <span
            className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700"
            title="This learner is enrolled in the course"
          >
            <ShieldCheck size={12} aria-hidden="true" />
            Verified learner
          </span>
        )}
        <time
          className="ml-auto text-xs text-slate-400"
          dateTime={review.creation_date}
        >
          {dayjs(review.creation_date).fromNow()}
        </time>
      </header>

      {review.body && (
        <p className="mt-2 whitespace-pre-line text-sm leading-relaxed text-slate-700">
          {review.body}
        </p>
      )}

      {review.creator_response && (
        <div className="mt-3 rounded-md border-l-2 border-primary/40 bg-slate-50 p-3">
          <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-600">
            <MessageSquare size={12} aria-hidden="true" />
            Response from the instructor
          </p>
          <p className="mt-1 whitespace-pre-line text-sm text-slate-700">
            {review.creator_response}
          </p>
        </div>
      )}

      <footer className="mt-3">
        <button
          type="button"
          // Disabled for anonymous visitors: the API requires a session, so an
          // enabled button would just produce a 403 with no explanation.
          disabled={!canVote || toggleHelpful.isPending}
          onClick={() => toggleHelpful.mutate(review.review_uuid)}
          aria-pressed={review.voted_helpful === true}
          className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 transition hover:border-slate-300 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          title={canVote ? undefined : 'Sign in to mark reviews helpful'}
        >
          <ThumbsUp
            size={12}
            aria-hidden="true"
            className={review.voted_helpful ? 'fill-current' : undefined}
          />
          Helpful
          {review.helpful_count > 0 && (
            <span className="tabular-nums">({review.helpful_count})</span>
          )}
        </button>
      </footer>
    </article>
  )
}

export default function CourseReviews({
  courseUuid,
  isAuthenticated = false,
}: {
  courseUuid: string
  isAuthenticated?: boolean
}) {
  const summaryQuery = useCourseRatingSummary(courseUuid)
  const listQuery = useCourseReviews(courseUuid, 1)

  // A failed request must not render as "no reviews" — that states something
  // untrue about the course. Say the ratings could not be loaded instead.
  if (summaryQuery.isError || listQuery.isError) {
    return (
      <section aria-labelledby="reviews-heading" className="space-y-3">
        <h2 id="reviews-heading" className="text-lg font-bold text-slate-900">
          Reviews
        </h2>
        <p role="status" className="text-sm text-slate-500">
          Ratings could not be loaded right now.
        </p>
      </section>
    )
  }

  if (summaryQuery.isLoading || listQuery.isLoading) {
    return (
      <section aria-labelledby="reviews-heading" className="space-y-3">
        <h2 id="reviews-heading" className="text-lg font-bold text-slate-900">
          Reviews
        </h2>
        <div
          aria-busy="true"
          className="h-24 animate-pulse rounded-lg bg-slate-100"
        />
      </section>
    )
  }

  const summary = summaryQuery.data as RatingSummary | undefined
  const reviews = (listQuery.data?.reviews ?? []) as CourseReviewPublic[]

  return (
    <section aria-labelledby="reviews-heading" className="space-y-4">
      <h2 id="reviews-heading" className="text-lg font-bold text-slate-900">
        Reviews
      </h2>

      {summary && <RatingSummaryPanel summary={summary} />}

      {reviews.length > 0 && (
        <div className="space-y-3">
          {reviews.map((review) => (
            <ReviewCard
              key={review.review_uuid}
              review={review}
              courseUuid={courseUuid}
              canVote={isAuthenticated}
            />
          ))}
        </div>
      )}
    </section>
  )
}
