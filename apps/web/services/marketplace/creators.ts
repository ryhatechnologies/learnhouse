import { getServerAPIUrl } from '@services/config/config'

export type PublicCreatorCourse = {
  course_uuid: string
  name: string
  description: string | null
  thumbnail_image: string | null
  organization_slug: string
  organization_uuid: string
}

export type PublicCreatorCoursePage = {
  items: PublicCreatorCourse[]
  page: number
  limit: number
  total: number
  total_pages: number
}

export type PublicCreator = {
  public_id: string
  username: string
  display_name: string
  biography: string | null
  profile_image: string | null
  courses: PublicCreatorCoursePage
}

export class CreatorNotFoundError extends Error {
  constructor() {
    super('Creator not found')
    this.name = 'CreatorNotFoundError'
  }
}

export async function getPublicCreator(
  identifier: string,
  page = 1,
  limit = 12,
): Promise<PublicCreator> {
  const url = new URL(
    `users/public/creators/${encodeURIComponent(identifier)}`,
    getServerAPIUrl(),
  )
  url.searchParams.set('page', String(page))
  url.searchParams.set('limit', String(limit))

  const response = await fetch(url, {
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  })

  if (response.status === 404) {
    throw new CreatorNotFoundError()
  }
  if (!response.ok) {
    throw new Error(`Creator profile request failed with status ${response.status}`)
  }

  return response.json() as Promise<PublicCreator>
}
