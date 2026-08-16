import type { Metadata } from 'next'
import { notFound } from 'next/navigation'

import CreatorProfile from '@components/Marketplace/CreatorProfile/CreatorProfile'
import {
  CreatorNotFoundError,
  getPublicCreator,
} from '@services/marketplace/creators'

type CreatorPageProps = {
  params: Promise<{ username: string }>
  searchParams: Promise<{ page?: string | string[] }>
}

function parsePage(value: string | string[] | undefined) {
  const raw = Array.isArray(value) ? value[0] : value
  if (!raw || !/^\d+$/.test(raw)) return 1
  const parsed = Number(raw)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1
}

async function getCreatorOrNotFound(identifier: string, page: number, limit: number) {
  try {
    return await getPublicCreator(identifier, page, limit)
  } catch (error) {
    if (error instanceof CreatorNotFoundError) notFound()
    throw error
  }
}

export async function generateMetadata({ params }: CreatorPageProps): Promise<Metadata> {
  const { username } = await params
  const creator = await getCreatorOrNotFound(username, 1, 1)
  const description = creator.biography || `Explore courses by ${creator.display_name}.`
  return {
    title: `${creator.display_name} — Creator`,
    description,
    alternates: { canonical: `/creators/${encodeURIComponent(creator.username)}` },
    openGraph: {
      title: `${creator.display_name} — Creator`,
      description,
      type: 'profile',
    },
    robots: { index: true, follow: true },
  }
}

export default async function CreatorPage({ params, searchParams }: CreatorPageProps) {
  const [{ username }, query] = await Promise.all([params, searchParams])
  const creator = await getCreatorOrNotFound(username, parsePage(query.page), 12)
  return <CreatorProfile creator={creator} />
}
