import { describe, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const WEB_ROOT = join(import.meta.dir, '..')
const read = (path) => readFileSync(join(WEB_ROOT, path), 'utf8')

const page = read('app/creators/[username]/page.tsx')
const loading = read('app/creators/[username]/loading.tsx')
const notFound = read('app/creators/[username]/not-found.tsx')
const error = read('app/creators/[username]/error.tsx')
const component = read('components/Marketplace/CreatorProfile/CreatorProfile.tsx')
const states = read('components/Marketplace/CreatorProfile/CreatorProfileState.tsx')
const service = read('services/marketplace/creators.ts')
const proxy = read('proxy.ts')

const publicFiles = [page, loading, notFound, error, component, states, service].join('\n')

describe('anonymous creator route', () => {
  test('fetches the dedicated public endpoint without tenant or session context', () => {
    expect(service).toContain('users/public/creators/')
    expect(service).toContain("cache: 'no-store'")
    expect(publicFiles).not.toContain('OrgContext')
    expect(publicFiles).not.toContain('useOrg')
    expect(publicFiles).not.toContain('useLHSession')
    expect(publicFiles).not.toContain('getServerSession')
  })

  test('stays at the apex with a true pass-through instead of a self-rewrite', () => {
    const creatorPassThrough = proxy.indexOf("pathname.startsWith('/creators/')")
    const creatorBranchEnd = proxy.indexOf('\n  }', creatorPassThrough)
    const tenantCatchAll = proxy.indexOf('11. Tenant-scoped rewrite')
    const creatorBranch = proxy.slice(creatorPassThrough, creatorBranchEnd)
    expect(creatorPassThrough).toBeGreaterThan(-1)
    expect(creatorBranch).toContain('NextResponse.next()')
    expect(creatorBranch).not.toContain('NextResponse.rewrite')
    expect(tenantCatchAll).toBeGreaterThan(creatorPassThrough)
  })

  test('has metadata and all route-level states', () => {
    const helperStart = page.indexOf('async function getCreatorOrNotFound')
    const metadataStart = page.indexOf('generateMetadata')
    const pageStart = page.indexOf('export default async function CreatorPage')
    expect(helperStart).toBeGreaterThan(-1)
    expect(page.slice(helperStart, metadataStart)).toContain('notFound()')
    expect(page.slice(metadataStart, pageStart)).toContain('getCreatorOrNotFound')
    expect(page.slice(pageStart)).toContain('getCreatorOrNotFound')
    expect(loading).toContain('CreatorProfileSkeleton')
    expect(notFound).toContain('CreatorProfileNotFound')
    expect(error).toContain("'use client'")
    expect(error).toContain('CreatorProfileError')
  })
})

describe('public creator allowlist', () => {
  test('types only the minimal creator and course projections', () => {
    for (const field of [
      'public_id',
      'username',
      'display_name',
      'biography',
      'profile_image',
      'course_uuid',
      'organization_slug',
      'organization_uuid',
    ]) {
      expect(service).toContain(field)
    }
  })

  test('never references prohibited broad user fields', () => {
    for (const field of [
      'email',
      'signup_method',
      'last_login',
      'is_superadmin',
      'roles',
      'org_memberships',
      'extra_metadata',
      'details:',
      'profile:',
    ]) {
      expect(publicFiles).not.toContain(field)
    }
  })
})

describe('accessible responsive profile', () => {
  test('renders semantic profile, courses, and pagination landmarks', () => {
    expect(component).toContain('<main')
    expect(component).toContain('<header')
    expect(component).toContain('<h1')
    expect(component).toContain('<section')
    expect(component).toContain('<article')
    expect(component).toContain('aria-labelledby="creator-courses-heading"')
    expect(component).toContain('aria-label="Course pages"')
  })

  test('uses a one-column mobile layout with larger breakpoints', () => {
    expect(component).toContain('grid-cols-1')
    expect(component).toContain('sm:grid-cols-2')
    expect(component).toContain('lg:grid-cols-3')
    expect(component).toContain('min-h-11')
  })
})
