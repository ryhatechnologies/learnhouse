import { afterEach, describe, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const webRoot = join(import.meta.dir, '..')
const pagePath = join(webRoot, 'app/admin/(dashboard)/organizations/[orgId]/page.tsx')
const pageSource = readFileSync(pagePath, 'utf8')
const apiSource = readFileSync(
  join(webRoot, '../api/src/routers/superadmin_orgs.py'),
  'utf8'
)

const nativeFetch = globalThis.fetch
const nativeWindow = globalThis.window
const nativeDocument = globalThis.document

globalThis.window = {
  location: { hostname: 'localhost', pathname: '/admin/organizations/1' },
  setTimeout,
  clearTimeout,
}
globalThis.document = { cookie: '' }

const { EMERGENCY_DELIST_TIMEOUT_MS, postEmergencyDelist } = await import(pagePath)

afterEach(() => {
  globalThis.fetch = nativeFetch
  globalThis.window.setTimeout = setTimeout
  globalThis.window.clearTimeout = clearTimeout
})

describe('superadmin marketplace emergency controls', () => {
  test('executes the one-way organization OFF request and returns operation feedback', async () => {
    let capturedUrl = ''
    let capturedOptions
    globalThis.fetch = async (url, options) => {
      capturedUrl = String(url)
      capturedOptions = options
      return new Response(
        JSON.stringify({
          operation_id: 'marketplace_org_test',
          audit_channel: 'structured_application_log',
          reason: 'Safety incident',
          explore: false,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    }

    const result = await postEmergencyDelist(
      'http://localhost/api/v1/superadmin/organizations/1/marketplace/emergency-delist',
      'access-token',
      { explore: false, reason: 'Safety incident' }
    )

    expect(capturedUrl).toEndWith('/superadmin/organizations/1/marketplace/emergency-delist')
    expect(capturedOptions.method).toBe('POST')
    expect(capturedOptions.credentials).toBe('include')
    expect(capturedOptions.cache).toBe('no-store')
    expect(capturedOptions.headers.Authorization).toBe('Bearer access-token')
    expect(JSON.parse(capturedOptions.body)).toEqual({
      explore: false,
      reason: 'Safety incident',
    })
    expect(capturedOptions.signal).toBeInstanceOf(AbortSignal)
    expect(result.operation_id).toBe('marketplace_org_test')
  })

  test('surfaces the backend detail through shared error handling', async () => {
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: 'Superadmin access required' }), {
        status: 403,
        headers: { 'Content-Type': 'application/json' },
      })

    await expect(
      postEmergencyDelist(
        'http://localhost/api/v1/superadmin/organizations/1/marketplace/emergency-delist',
        'ordinary-token',
        { explore: false, reason: 'Must fail' }
      )
    ).rejects.toThrow('Superadmin access required')
  })

  test('aborts a stalled emergency request with actionable feedback', async () => {
    globalThis.window.setTimeout = (callback) => {
      callback()
      return 1
    }
    globalThis.window.clearTimeout = () => {}
    globalThis.fetch = async (_url, options) => {
      if (options.signal.aborted) {
        throw new DOMException('Aborted', 'AbortError')
      }
      return new Promise(() => {})
    }

    await expect(
      postEmergencyDelist(
        'http://localhost/api/v1/superadmin/organizations/1/courses/9/emergency-delist',
        'access-token',
        { public: false, reason: 'Safety incident' }
      )
    ).rejects.toThrow('Emergency delisting timed out')
    expect(EMERGENCY_DELIST_TIMEOUT_MS).toBe(15_000)
  })

  test('uses explicit discovery loading/error state instead of forging OFF', () => {
    expect(pageSource).toContain("typeof marketplaceOrg?.explore === 'boolean'")
    expect(pageSource).toContain("? 'Loading status'")
    expect(pageSource).toContain("? 'Status unavailable'")
    expect(pageSource).toContain('Retry marketplace status')
    expect(pageSource).toContain('disabled={marketplaceListed !== true}')
    expect(pageSource).toContain('refetchInterval: (query) => query.state.data?.explore ? 15_000 : false')
    expect(apiSource).toContain('explore: bool = False')
  })

  test('uses accessible confirmation, bounded reason, and non-blocking refresh', () => {
    expect(pageSource).toContain('<Dialog open onOpenChange=')
    expect(pageSource).toContain('<DialogContent')
    expect(pageSource).toContain('autoFocus')
    expect(pageSource).toContain('Reason for emergency action')
    expect(pageSource).toContain('maxLength={500}')
    expect(pageSource).toContain('disabled={submitting || !trimmedReason || reason.length > 500}')
    expect(pageSource).toContain('void queryClient.invalidateQueries({ queryKey: marketplaceOrgKey })')
    expect(pageSource).toContain('void queryClient.invalidateQueries({ queryKey: coursesQueryKey })')
  })

  test('has no UI or API payload path that grants marketplace consent', () => {
    expect(pageSource).toContain('{ explore: false, reason }')
    expect(pageSource).toContain('{ public: false, reason }')
    expect(pageSource).not.toContain('{ explore: true, reason }')
    expect(pageSource).not.toContain('{ public: true, reason }')
    expect(pageSource).toContain('Tenant opt-in cannot be granted here')
    expect(pageSource).toContain('only removes marketplace exposure')

    expect(apiSource).toContain('explore: Literal[False]')
    expect(apiSource).toContain('public: Literal[False]')
    expect(apiSource).toContain('course.public = False')
    expect(apiSource).not.toContain('course.published = False')
  })
})

process.on('exit', () => {
  globalThis.fetch = nativeFetch
  globalThis.window = nativeWindow
  globalThis.document = nativeDocument
})
