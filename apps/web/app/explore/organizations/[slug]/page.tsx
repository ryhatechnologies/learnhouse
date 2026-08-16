import type { Metadata } from 'next'
import MarketplaceOrganizationProfile from '@components/Marketplace/OrganizationProfile'

interface OrganizationPageProps {
  params: Promise<{ slug: string }>
  searchParams: Promise<{ page?: string | string[] }>
}

function positivePage(value: string | string[] | undefined): number {
  const first = Array.isArray(value) ? value[0] : value
  const parsed = Number.parseInt(first ?? '', 10)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1
}

export async function generateMetadata({ params }: OrganizationPageProps): Promise<Metadata> {
  const { slug } = await params
  const canonical = `/explore/organizations/${encodeURIComponent(slug)}`
  return {
    title: 'Public organization',
    description: 'View this organization and its free public courses on LearnHouse.',
    alternates: { canonical },
    openGraph: {
      title: 'Public organization on LearnHouse',
      description: 'View this organization and its free public courses on LearnHouse.',
      type: 'website',
      url: canonical,
    },
  }
}

export default async function MarketplaceOrganizationPage({ params, searchParams }: OrganizationPageProps) {
  const [{ slug }, query] = await Promise.all([params, searchParams])
  const page = positivePage(query.page)
  return <MarketplaceOrganizationProfile key={`${slug}:${String(page)}`} slug={slug} page={page} />
}
