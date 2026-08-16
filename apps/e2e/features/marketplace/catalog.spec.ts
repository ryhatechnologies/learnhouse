import { expect, test, type Page, type Route } from '@playwright/test'
import { API_URL } from '../../core/instance'

const organization = {
  org_uuid: 'org-open-learning-lab',
  slug: 'open-learning-lab',
  name: 'Open Learning Lab',
  logo_image: null,
}

const courses = Array.from({ length: 13 }, (_, index) => ({
  course_uuid: `public-course-${index + 1}`,
  name: index === 0 ? 'Practical TypeScript' : `Public Course ${index + 1}`,
  description: `A free public course number ${index + 1}.`,
  thumbnail_image: null,
  organization,
}))

const detail = {
  ...courses[0],
  about: 'Build reliable applications with modern TypeScript.',
  learnings: JSON.stringify([{ text: 'Model data safely' }, { text: 'Narrow unknown values' }]),
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

async function mockMarketplace(page: Page) {
  await page.route(`${API_URL}/explore/**`, async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
    const prefix = new URL(API_URL).pathname.replace(/\/$/, '')
    const explorePath = path.slice(prefix.length)

    if (explorePath === '/explore/courses') {
      const query = (url.searchParams.get('search') ?? '').toLowerCase()
      const currentPage = Number(url.searchParams.get('page') ?? '1')
      const matching = query
        ? courses.filter((course) => course.name.toLowerCase().includes(query))
        : courses
      const pageSize = Number(url.searchParams.get('limit') ?? '12')
      const start = (currentPage - 1) * pageSize
      return json(route, {
        items: matching.slice(start, start + pageSize),
        page: currentPage,
        limit: pageSize,
        total: matching.length,
      })
    }
    if (explorePath === '/explore/courses/public-course-1') return json(route, detail)
    if (explorePath === '/explore/courses/hidden-course') return json(route, { detail: 'Not found' }, 404)
    if (explorePath === '/explore/organizations/open-learning-lab') {
      return json(route, {
        ...organization,
        description: 'An organization sharing practical knowledge with everyone.',
        thumbnail_image: null,
        links: { website: 'https://example.com' },
      })
    }
    if (explorePath === '/explore/organizations/org-open-learning-lab/courses') {
      return json(route, {
        items: courses.slice(0, 3),
        page: 1,
        limit: 12,
        total: 3,
      })
    }
    return json(route, { detail: 'Not found' }, 404)
  })
}

test.beforeEach(async ({ page }) => {
  await mockMarketplace(page)
})

test('apex catalog supports URL search and pagination without tenant rewrite', async ({ page }) => {
  await page.goto('/explore')
  await expect(page).toHaveURL(/\/explore$/)
  await expect(page.getByRole('heading', { name: 'Learn something new, for free' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Practical TypeScript' })).toBeVisible()
  await expect(page.getByText('13 courses found')).toBeVisible()

  await page.getByLabel('Page 2').click()
  await expect(page).toHaveURL(/\/explore\?page=2$/)
  await expect(page.getByRole('heading', { name: 'Public Course 13' })).toBeVisible()

  await page.goto('/explore?page=999')
  await expect(page).toHaveURL(/\/explore\?page=2$/)
  await expect(page.getByRole('heading', { name: 'Public Course 13' })).toBeVisible()

  const search = page.getByLabel('Search free courses')
  await search.fill('TypeScript')
  await expect(page).toHaveURL(/q=TypeScript/)
  await expect(page).not.toHaveURL(/page=2/)
  await expect(page.getByRole('heading', { name: 'Practical TypeScript' })).toBeVisible()

  await search.fill('no match')
  await expect(page.getByRole('heading', { name: 'No courses found for “no match”' })).toBeVisible()
  await page.getByRole('link', { name: 'Clear search' }).click()
  await expect(page).toHaveURL(/\/explore$/)
})

test('renders course and organization public details', async ({ page }) => {
  await page.goto('/explore/courses/public-course-1')
  await expect(page.getByRole('heading', { name: 'Practical TypeScript' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'What you’ll learn' })).toBeVisible()
  await page.getByRole('link', { name: 'Open Learning Lab' }).click()
  await expect(page).toHaveURL(/\/explore\/organizations\/open-learning-lab$/)
  await expect(page.getByRole('heading', { name: 'Open Learning Lab' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Public courses' })).toBeVisible()
})

test('renders marketplace not-found for a hidden course', async ({ page }) => {
  await page.goto('/explore/courses/hidden-course')
  await expect(page.getByRole('heading', { name: 'Course not found' })).toBeVisible()
  await expect(page.getByText('not available in the public marketplace')).toBeVisible()
})

test('renders an error and retries failed catalog requests', async ({ page }) => {
  let failed = false
  await page.unroute(`${API_URL}/explore/**`)
  await page.route(`${API_URL}/explore/**`, async (route) => {
    if (!failed) {
      failed = true
      return json(route, { detail: 'Unavailable' }, 503)
    }
    return json(route, { items: [], page: 1, limit: 12, total: 0 })
  })
  await page.goto('/explore')
  await expect(page.getByRole('heading', { name: 'We couldn’t load Explore' })).toBeVisible()
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('heading', { name: 'No public courses yet' })).toBeVisible()
})

test('catalog fits a mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/explore')
  await expect(page.getByRole('heading', { name: 'Practical TypeScript' })).toBeVisible()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  expect(overflow).toBeLessThanOrEqual(1)
})
