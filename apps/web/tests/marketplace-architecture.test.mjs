import { describe, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'

const proxy = readFileSync(new URL('../proxy.ts', import.meta.url), 'utf8')
const marketplaceFiles = [
  '../app/explore/page.tsx',
  '../app/explore/courses/[courseId]/page.tsx',
  '../app/explore/organizations/[slug]/page.tsx',
  '../components/Marketplace/CatalogResults.tsx',
  '../components/Marketplace/CourseDetail.tsx',
  '../components/Marketplace/OrganizationProfile.tsx',
  '../services/marketplace/marketplace.ts',
].map((path) => readFileSync(new URL(path, import.meta.url), 'utf8')).join('\n')

describe('marketplace architecture', () => {
  test('passes /explore through before the tenant catch-all', () => {
    const passThrough = proxy.indexOf("pathname === '/explore' || pathname.startsWith('/explore/')")
    const tenantCatchAll = proxy.indexOf('`/orgs/${resolved.slug}${pathname}${search}`')
    expect(passThrough).toBeGreaterThan(-1)
    expect(passThrough).toBeLessThan(tenantCatchAll)
  })

  test('does not use tenant OrgContext or tenant media directories', () => {
    expect(marketplaceFiles).not.toContain('OrgContext')
    expect(marketplaceFiles).not.toContain('getCourseThumbnailMediaDirectory')
    expect(marketplaceFiles).not.toContain('getOrgLogoMediaDirectory')
  })

  test('uses only the anonymous marketplace service contract', () => {
    expect(marketplaceFiles).toContain('explore/courses')
    expect(marketplaceFiles).toContain('explore/organizations')
    expect(marketplaceFiles).not.toContain('Authorization')
  })
})
