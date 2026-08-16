import type { Metadata } from 'next'
import { Suspense } from 'react'
import MarketplaceCatalogResults from '@components/Marketplace/CatalogResults'
import MarketplaceSearchFilters from '@components/Marketplace/SearchFilters'

export const metadata: Metadata = {
  title: 'Explore free courses',
  description: 'Search free public courses from organizations across LearnHouse.',
  alternates: { canonical: '/explore' },
  openGraph: {
    title: 'Explore free courses on LearnHouse',
    description: 'Search free public courses from organizations across LearnHouse.',
    type: 'website',
    url: '/explore',
  },
}

type SearchParams = Promise<{ q?: string | string[]; page?: string | string[] }>

function first(value: string | string[] | undefined): string {
  return Array.isArray(value) ? value[0] ?? '' : value ?? ''
}

function positivePage(value: string): number {
  const parsed = Number.parseInt(value, 10)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1
}

export default async function ExplorePage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams
  const query = first(params.q).trim().slice(0, 200)
  const page = positivePage(first(params.page))

  return (
    <div>
      <section className="rounded-3xl bg-gradient-to-br from-slate-950 via-violet-950 to-slate-900 px-5 py-12 text-white sm:px-10 sm:py-16" aria-labelledby="explore-heading">
        <p className="text-sm font-semibold uppercase tracking-[0.18em] text-violet-200">Open-course catalog</p>
        <h1 id="explore-heading" className="mt-4 max-w-3xl text-3xl font-bold tracking-tight sm:text-5xl">Learn something new, for free</h1>
        <p className="mt-4 max-w-2xl text-base leading-7 text-slate-200 sm:text-lg">Discover public courses shared by organizations across the LearnHouse community.</p>
        <div className="mt-8">
          <Suspense fallback={<div className="h-12 max-w-2xl animate-pulse rounded-xl bg-white/20" />}>
            <MarketplaceSearchFilters key={query} initialQuery={query} />
          </Suspense>
        </div>
      </section>
      <div className="mt-10">
        <MarketplaceCatalogResults key={`${query}:${String(page)}`} query={query} page={page} />
      </div>
    </div>
  )
}
