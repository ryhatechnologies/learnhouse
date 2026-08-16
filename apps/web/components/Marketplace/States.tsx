import { BookOpen, CircleAlert, SearchX } from 'lucide-react'
import Link from 'next/link'

export function MarketplaceEmptyState({ query }: { query?: string }) {
  return (
    <section className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-16 text-center" aria-labelledby="empty-title">
      {query ? <SearchX aria-hidden="true" className="mx-auto h-10 w-10 text-slate-400" /> : <BookOpen aria-hidden="true" className="mx-auto h-10 w-10 text-slate-400" />}
      <h2 id="empty-title" className="mt-4 text-xl font-semibold text-slate-950">
        {query ? `No courses found for “${query}”` : 'No public courses yet'}
      </h2>
      <p className="mx-auto mt-2 max-w-md text-slate-600">
        {query ? 'Try a different topic or clear your search to browse every course.' : 'Check back soon as organizations publish courses for everyone.'}
      </p>
      {query ? (
        <Link href="/explore" className="mt-6 inline-flex rounded-lg bg-slate-950 px-5 py-3 text-sm font-semibold text-white hover:bg-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2">
          Clear search
        </Link>
      ) : null}
    </section>
  )
}

export function MarketplaceErrorState({ reset }: { reset: () => void }) {
  return (
    <section className="mx-auto max-w-xl rounded-2xl border border-rose-200 bg-white px-6 py-14 text-center" aria-labelledby="error-title">
      <CircleAlert aria-hidden="true" className="mx-auto h-10 w-10 text-rose-600" />
      <h1 id="error-title" className="mt-4 text-2xl font-semibold text-slate-950">We couldn’t load Explore</h1>
      <p className="mt-2 text-slate-600">The public catalog is temporarily unavailable. Try again in a moment.</p>
      <button onClick={reset} className="mt-6 rounded-lg bg-slate-950 px-5 py-3 text-sm font-semibold text-white hover:bg-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2">
        Try again
      </button>
    </section>
  )
}

export function MarketplaceNotFoundState({ resource }: { resource: 'course' | 'organization' }) {
  return (
    <section className="mx-auto max-w-xl rounded-2xl border border-slate-200 bg-white px-6 py-14 text-center" aria-labelledby="not-found-title">
      <SearchX aria-hidden="true" className="mx-auto h-10 w-10 text-slate-400" />
      <h1 id="not-found-title" className="mt-4 text-2xl font-semibold text-slate-950">
        {resource === 'course' ? 'Course not found' : 'Organization not found'}
      </h1>
      <p className="mt-2 text-slate-600">
        This {resource} is not available in the public marketplace.
      </p>
      <Link href="/explore" className="mt-6 inline-flex rounded-lg bg-slate-950 px-5 py-3 text-sm font-semibold text-white hover:bg-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2">
        Browse public courses
      </Link>
    </section>
  )
}

export function MarketplaceGridSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3" aria-label="Loading courses" aria-busy="true">
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <div className="aspect-[16/9] animate-pulse bg-slate-200" />
          <div className="space-y-3 p-5">
            <div className="h-4 w-2/5 animate-pulse rounded bg-slate-200" />
            <div className="h-6 w-4/5 animate-pulse rounded bg-slate-200" />
            <div className="h-4 w-full animate-pulse rounded bg-slate-100" />
            <div className="h-4 w-3/4 animate-pulse rounded bg-slate-100" />
          </div>
        </div>
      ))}
    </div>
  )
}
