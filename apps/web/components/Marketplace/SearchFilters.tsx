'use client'

import { Search, X } from 'lucide-react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useEffect, useState } from 'react'
import type { SyntheticEvent } from 'react'

export default function MarketplaceSearchFilters({ initialQuery }: { initialQuery: string }) {
  const router = useRouter()
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const [query, setQuery] = useState(initialQuery)

  useEffect(() => {
    const normalized = query.trim()
    if (normalized === initialQuery) return
    const timeout = window.setTimeout(() => {
      const params = new URLSearchParams(searchParams.toString())
      if (normalized) params.set('q', normalized)
      else params.delete('q')
      params.delete('page')
      const next = params.toString()
      router.replace(next ? `${pathname}?${next}` : pathname, { scroll: false })
    }, 350)
    return () => { window.clearTimeout(timeout) }
  }, [initialQuery, pathname, query, router, searchParams])

  function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    const params = new URLSearchParams(searchParams.toString())
    const normalized = query.trim()
    if (normalized) params.set('q', normalized)
    else params.delete('q')
    params.delete('page')
    const next = params.toString()
    router.push(next ? `${pathname}?${next}` : pathname)
  }

  function clear() {
    setQuery('')
    const params = new URLSearchParams(searchParams.toString())
    params.delete('q')
    params.delete('page')
    const next = params.toString()
    router.push(next ? `${pathname}?${next}` : pathname)
  }

  return (
    <form onSubmit={submit} role="search" className="flex w-full max-w-2xl items-center gap-2">
      <label htmlFor="marketplace-search" className="sr-only">Search free courses</label>
      <div className="relative min-w-0 flex-1">
        <Search aria-hidden="true" className="pointer-events-none absolute start-4 top-1/2 h-5 w-5 -translate-y-1/2 text-slate-500" />
        <input
          id="marketplace-search"
          name="q"
          type="search"
          value={query}
          onChange={(event) => { setQuery(event.target.value) }}
          placeholder="Search courses or topics"
          className="h-12 w-full rounded-xl border border-slate-300 bg-white ps-12 pe-11 text-base text-slate-950 outline-none transition placeholder:text-slate-500 focus:border-violet-500 focus:ring-2 focus:ring-violet-200"
        />
        {query ? (
          <button
            type="button"
            onClick={clear}
            className="absolute end-2 top-1/2 rounded-md p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-950 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
            aria-label="Clear search"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        ) : null}
      </div>
      <button
        type="submit"
        className="h-12 rounded-xl bg-slate-950 px-5 text-sm font-semibold text-white transition hover:bg-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500 focus-visible:ring-offset-2"
      >
        Search
      </button>
    </form>
  )
}
