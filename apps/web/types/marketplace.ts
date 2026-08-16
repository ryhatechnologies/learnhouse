export interface MarketplaceOrganizationSummary {
  slug: string
  name: string
  logoUrl: string | null
}

export interface MarketplaceCourseCard {
  identifier: string
  title: string
  description: string
  thumbnailUrl: string | null
  organization: MarketplaceOrganizationSummary
}

export interface MarketplacePage<T> {
  items: T[]
  page: number
  pageSize: number
  totalItems: number
  totalPages: number
}

export interface MarketplaceCourseDetail extends MarketplaceCourseCard {
  about: string
  learnings: string[]
}

export interface MarketplaceOrganizationProfile extends MarketplaceOrganizationSummary {
  orgUuid: string
  description: string
  bannerUrl: string | null
  websiteUrl: string | null
}

export interface MarketplaceCatalogQuery {
  query?: string
  page?: number
  pageSize?: number
}
