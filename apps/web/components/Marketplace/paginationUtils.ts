export type MarketplacePageItem = number | 'ellipsis-start' | 'ellipsis-end'

export function getMarketplacePageItems(currentPage: number, totalPages: number): MarketplacePageItem[] {
  if (totalPages <= 0) return []
  if (totalPages <= 7) return Array.from({ length: totalPages }, (_, index) => index + 1)

  const current = Math.min(totalPages, Math.max(1, currentPage))
  if (current <= 4) return [1, 2, 3, 4, 5, 'ellipsis-end', totalPages]
  if (current >= totalPages - 3) {
    return [1, 'ellipsis-start', totalPages - 4, totalPages - 3, totalPages - 2, totalPages - 1, totalPages]
  }
  return [1, 'ellipsis-start', current - 1, current, current + 1, 'ellipsis-end', totalPages]
}

export function marketplacePageHref(pathname: string, page: number, query?: string): string {
  const params = new URLSearchParams()
  if (query?.trim()) params.set('q', query.trim())
  if (page > 1) params.set('page', String(page))
  const search = params.toString()
  return search ? `${pathname}?${search}` : pathname
}
