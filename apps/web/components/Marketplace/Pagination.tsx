import { ChevronLeft, ChevronRight } from 'lucide-react'
import Link from 'next/link'
import { getMarketplacePageItems, marketplacePageHref } from './paginationUtils'

interface MarketplacePaginationProps {
  currentPage: number
  totalPages: number
  pathname: string
  query?: string
}

export default function MarketplacePagination({ currentPage, totalPages, pathname, query }: MarketplacePaginationProps) {
  const items = getMarketplacePageItems(currentPage, totalPages)
  if (items.length <= 1) return null

  const linkClass = 'inline-flex h-10 min-w-10 items-center justify-center rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 transition hover:border-violet-400 hover:text-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500'

  return (
    <nav aria-label="Course results pages" className="mt-10 flex flex-wrap items-center justify-center gap-2">
      {currentPage > 1 ? (
        <Link className={linkClass} href={marketplacePageHref(pathname, currentPage - 1, query)} aria-label="Previous page">
          <ChevronLeft aria-hidden="true" className="h-4 w-4 rtl:rotate-180" />
        </Link>
      ) : null}
      {items.map((item) => typeof item === 'number' ? (
        <Link
          key={item}
          href={marketplacePageHref(pathname, item, query)}
          aria-label={`Page ${String(item)}`}
          aria-current={item === currentPage ? 'page' : undefined}
          className={`${linkClass} ${item === currentPage ? 'border-slate-950 bg-slate-950 text-white hover:border-slate-950 hover:text-white' : ''}`}
        >
          {item}
        </Link>
      ) : (
        <span key={item} aria-hidden="true" className="px-1 text-slate-500">…</span>
      ))}
      {currentPage < totalPages ? (
        <Link className={linkClass} href={marketplacePageHref(pathname, currentPage + 1, query)} aria-label="Next page">
          <ChevronRight aria-hidden="true" className="h-4 w-4 rtl:rotate-180" />
        </Link>
      ) : null}
    </nav>
  )
}
