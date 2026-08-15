'use client'

import React from 'react'
import { Star } from 'lucide-react'
import { MAX_RATING, MIN_RATING } from '@services/reviews/reviews'

/**
 * Star rating display and input.
 *
 * Accessibility is the point of the two modes being one component: a read-only
 * rating is a single labelled image (five separate "star" nodes would be read
 * out as noise), while an editable rating is a real radio group so it is
 * keyboard operable and announces the current selection. Rendering interactive
 * stars as clickable <div>s — the common shortcut — is unreachable by keyboard.
 */

interface StarRatingProps {
  /** null renders an empty (unrated) row rather than zero stars. */
  rating: number | null
  size?: number
  className?: string
}

export function StarRating({ rating, size = 16, className = '' }: StarRatingProps) {
  const value = rating ?? 0
  const label =
    rating === null
      ? 'Not yet rated'
      : `Rated ${rating.toFixed(1)} out of ${MAX_RATING}`

  return (
    <span
      className={`inline-flex items-center gap-0.5 ${className}`}
      role="img"
      aria-label={label}
    >
      {Array.from({ length: MAX_RATING }, (_, index) => {
        const filled = index < Math.round(value)
        return (
          <Star
            key={index}
            size={size}
            // aria-hidden on every star: the wrapper already carries the whole
            // rating as one accessible label.
            aria-hidden="true"
            className={
              filled
                ? 'fill-amber-400 text-amber-400'
                : 'fill-transparent text-slate-300'
            }
          />
        )
      })}
    </span>
  )
}

interface StarRatingInputProps {
  value: number
  onChange: (rating: number) => void
  disabled?: boolean
  size?: number
}

export function StarRatingInput({
  value,
  onChange,
  disabled = false,
  size = 24,
}: StarRatingInputProps) {
  return (
    <div role="radiogroup" aria-label="Your rating" className="inline-flex gap-1">
      {Array.from({ length: MAX_RATING }, (_, index) => {
        const star = index + MIN_RATING
        const selected = star === value
        return (
          <button
            key={star}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={`${star} star${star === 1 ? '' : 's'}`}
            disabled={disabled}
            onClick={() => onChange(star)}
            className="rounded p-0.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Star
              size={size}
              aria-hidden="true"
              className={
                star <= value
                  ? 'fill-amber-400 text-amber-400'
                  : 'fill-transparent text-slate-300 hover:text-amber-300'
              }
            />
          </button>
        )
      })}
    </div>
  )
}
