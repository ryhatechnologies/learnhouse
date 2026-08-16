'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { getMarketplaceCourses } from '@services/marketplace/marketplace'
import type { MarketplacePage, MarketplaceCourseCard } from '@/types/marketplace'
import MarketplaceCourseGrid from './CourseGrid'
import MarketplacePagination from './Pagination'
import { marketplacePageHref } from './paginationUtils'
import { MarketplaceEmptyState, MarketplaceErrorState, MarketplaceGridSkeleton } from './States'

interface CatalogResultsProps {
  query: string
  page: number
}

export default function MarketplaceCatalogResults({ query, page }: CatalogResultsProps) {
  const router = useRouter()
  const [result, setResult] = useState<MarketplacePage<MarketplaceCourseCard> | null>(null)
  const [error, setError] = useState(false)
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let active = true
    getMarketplaceCourses({ query, page })
      .then((next) => {
        if (!active) return
        if (next.totalPages > 0 && page > next.totalPages) {
          router.replace(marketplacePageHref('/explore', next.totalPages, query))
          return
        }
        setResult(next)
      })
      .catch(() => {
        if (active) setError(true)
      })
    return () => { active = false }
  }, [page, query, retry, router])

  if (error) {
    return <MarketplaceErrorState reset={() => {
      setError(false)
      setResult(null)
      setRetry((value) => value + 1)
    }} />
  }
  if (!result) return <MarketplaceGridSkeleton />
  if (result.items.length === 0) return <MarketplaceEmptyState query={query} />

  return (
    <section aria-label="Course results">
      <p className="mb-5 text-sm text-slate-600" aria-live="polite">
        {result.totalItems} {result.totalItems === 1 ? 'course' : 'courses'} found
      </p>
      <MarketplaceCourseGrid courses={result.items} />
      <MarketplacePagination
        currentPage={result.page}
        totalPages={result.totalPages}
        pathname="/explore"
        query={query}
      />
    </section>
  )
}
