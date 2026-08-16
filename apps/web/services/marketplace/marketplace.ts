import { getAPIUrl } from '@services/config/config'
import type {
  MarketplaceCatalogQuery,
  MarketplaceCourseCard,
  MarketplaceCourseDetail,
  MarketplaceOrganizationProfile,
  MarketplaceOrganizationSummary,
  MarketplacePage,
} from '@/types/marketplace'

const DEFAULT_PAGE_SIZE = 12
const MAX_PAGE_SIZE = 48

export class MarketplaceRequestError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message)
    this.name = 'MarketplaceRequestError'
  }
}

export function isMarketplaceNotFound(error: unknown): boolean {
  return error instanceof MarketplaceRequestError && error.status === 404
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new MarketplaceRequestError(`Invalid ${label} response`, 502)
  }
  return value as Record<string, unknown>
}

function string(value: unknown, label: string): string {
  if (typeof value !== 'string' || !value.trim()) {
    throw new MarketplaceRequestError(`Invalid ${label} response`, 502)
  }
  return value.trim()
}

function optionalString(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function optionalPublicUrl(value: unknown): string | null {
  const candidate = optionalString(value)
  if (!candidate) return null
  if (candidate.startsWith('/') && !candidate.startsWith('//')) return candidate
  try {
    const url = new URL(candidate)
    return url.protocol === 'http:' || url.protocol === 'https:' ? candidate : null
  } catch {
    return null
  }
}

function nonNegativeInteger(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
    ? value
    : fallback
}

function parseOrganizationSummary(value: unknown): MarketplaceOrganizationSummary {
  const raw = record(value, 'marketplace organization')
  return {
    slug: string(raw.slug, 'organization slug'),
    name: string(raw.name, 'organization name'),
    logoUrl: optionalPublicUrl(raw.logo_image ?? raw.logo_url ?? raw.logoUrl),
  }
}

function parseCourseCard(value: unknown): MarketplaceCourseCard {
  const raw = record(value, 'marketplace course')
  return {
    identifier: string(
      raw.public_identifier ?? raw.identifier ?? raw.course_uuid,
      'course identifier',
    ),
    title: string(raw.name ?? raw.title, 'course title'),
    description: optionalString(raw.description) ?? '',
    thumbnailUrl: optionalPublicUrl(
      raw.thumbnail_url ?? raw.thumbnailUrl ?? raw.thumbnail_image,
    ),
    organization: parseOrganizationSummary(raw.organization),
  }
}

function parseLearnings(value: unknown): string[] {
  if (value == null || value === '') return []

  let learnings = value
  if (typeof value === 'string') {
    try {
      learnings = JSON.parse(value) as unknown
    } catch {
      return value
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
    }
  }
  if (!Array.isArray(learnings)) {
    throw new MarketplaceRequestError('Invalid course learnings response', 502)
  }
  return learnings.map((learning) => {
    if (typeof learning === 'string') return string(learning, 'course learning')
    const raw = record(learning, 'course learning')
    return string(raw.text ?? raw.title ?? raw.name, 'course learning text')
  })
}

function parseCourseDetail(value: unknown): MarketplaceCourseDetail {
  const raw = record(value, 'marketplace course detail')
  const card = parseCourseCard(raw)
  return {
    ...card,
    about: optionalString(raw.about) ?? card.description,
    learnings: parseLearnings(raw.learnings),
  }
}

function profileWebsiteUrl(raw: Record<string, unknown>): string | null {
  const direct = optionalPublicUrl(raw.website_url ?? raw.websiteUrl)
  if (direct) return direct
  if (!raw.links || typeof raw.links !== 'object' || Array.isArray(raw.links)) return null
  const links = raw.links as Record<string, unknown>
  return optionalPublicUrl(links.website ?? links.homepage ?? links.url)
}

function parseOrganizationProfile(value: unknown): MarketplaceOrganizationProfile {
  const raw = record(value, 'marketplace organization profile')
  return {
    ...parseOrganizationSummary(raw),
    orgUuid: string(raw.org_uuid ?? raw.orgUuid, 'organization UUID'),
    description: optionalString(raw.description ?? raw.about) ?? '',
    bannerUrl: optionalPublicUrl(
      raw.thumbnail_image ?? raw.banner_url ?? raw.bannerUrl,
    ),
    websiteUrl: profileWebsiteUrl(raw),
  }
}

function parsePage<T>(
  value: unknown,
  itemParser: (item: unknown) => T,
  requestedPage: number,
  requestedPageSize: number,
): MarketplacePage<T> {
  const raw = record(value, 'marketplace page')
  const items = raw.items ?? raw.data ?? raw.results
  if (!Array.isArray(items)) {
    throw new MarketplaceRequestError('Invalid marketplace page items response', 502)
  }
  const page = Math.max(1, nonNegativeInteger(raw.page ?? raw.current_page, requestedPage))
  const pageSize = Math.max(1, nonNegativeInteger(raw.page_size ?? raw.limit, requestedPageSize))
  const totalItems = nonNegativeInteger(raw.total_items ?? raw.total, items.length)
  const totalPages = nonNegativeInteger(
    raw.total_pages ?? raw.pages,
    totalItems === 0 ? 0 : Math.ceil(totalItems / pageSize),
  )
  return { items: items.map(itemParser), page, pageSize, totalItems, totalPages }
}

async function request(path: string): Promise<unknown> {
  const response = await fetch(`${getAPIUrl()}${path}`, {
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  })
  if (!response.ok) {
    throw new MarketplaceRequestError(
      response.status === 404 ? 'Marketplace resource not found' : 'Marketplace request failed',
      response.status,
    )
  }
  try {
    return await response.json()
  } catch {
    throw new MarketplaceRequestError('Invalid marketplace JSON response', 502)
  }
}

function normalizedQuery(query: MarketplaceCatalogQuery) {
  return {
    query: query.query?.trim() ?? '',
    page: Math.max(1, Math.floor(query.page ?? 1)),
    pageSize: Math.min(MAX_PAGE_SIZE, Math.max(1, Math.floor(query.pageSize ?? DEFAULT_PAGE_SIZE))),
  }
}

export async function getMarketplaceCourses(
  query: MarketplaceCatalogQuery = {},
): Promise<MarketplacePage<MarketplaceCourseCard>> {
  const normalized = normalizedQuery(query)
  const params = new URLSearchParams({
    page: String(normalized.page),
    limit: String(normalized.pageSize),
  })
  if (normalized.query) params.set('search', normalized.query)
  return parsePage(
    await request(`explore/courses?${params}`),
    parseCourseCard,
    normalized.page,
    normalized.pageSize,
  )
}

export async function getMarketplaceCourse(identifier: string): Promise<MarketplaceCourseDetail> {
  return parseCourseDetail(await request(`explore/courses/${encodeURIComponent(identifier)}`))
}

export async function getMarketplaceOrganization(slug: string): Promise<MarketplaceOrganizationProfile> {
  return parseOrganizationProfile(await request(`explore/organizations/${encodeURIComponent(slug)}`))
}

export async function getMarketplaceOrganizationCourses(
  orgUuid: string,
  query: MarketplaceCatalogQuery = {},
): Promise<MarketplacePage<MarketplaceCourseCard>> {
  const normalized = normalizedQuery(query)
  const params = new URLSearchParams({
    page: String(normalized.page),
    limit: String(normalized.pageSize),
  })
  return parsePage(
    await request(`explore/organizations/${encodeURIComponent(orgUuid)}/courses?${params}`),
    parseCourseCard,
    normalized.page,
    normalized.pageSize,
  )
}
