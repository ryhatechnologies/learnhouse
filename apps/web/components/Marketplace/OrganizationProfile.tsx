'use client'

import { ArrowLeft, ArrowUpRight, Building2 } from 'lucide-react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useEffect, useState } from 'react'
import {
  getMarketplaceOrganization,
  getMarketplaceOrganizationCourses,
  isMarketplaceNotFound,
} from '@services/marketplace/marketplace'
import type {
  MarketplaceCourseCard,
  MarketplaceOrganizationProfile as Organization,
  MarketplacePage,
} from '@/types/marketplace'
import MarketplaceCourseGrid from './CourseGrid'
import MarketplaceImage from './MarketplaceImage'
import MarketplacePagination from './Pagination'
import { marketplacePageHref } from './paginationUtils'
import { MarketplaceEmptyState, MarketplaceErrorState, MarketplaceGridSkeleton, MarketplaceNotFoundState } from './States'

export default function MarketplaceOrganizationProfile({ slug, page }: { slug: string; page: number }) {
  const router = useRouter()
  const [organization, setOrganization] = useState<Organization | null>(null)
  const [courses, setCourses] = useState<MarketplacePage<MarketplaceCourseCard> | null>(null)
  const [state, setState] = useState<'loading' | 'error' | 'not-found'>('loading')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let active = true
    getMarketplaceOrganization(slug)
      .then(async (nextOrganization) => {
        const nextCourses = await getMarketplaceOrganizationCourses(nextOrganization.orgUuid, { page })
        if (!active) return
        if (nextCourses.totalPages > 0 && page > nextCourses.totalPages) {
          router.replace(
            marketplacePageHref(
              `/explore/organizations/${encodeURIComponent(slug)}`,
              nextCourses.totalPages,
            ),
          )
          return
        }
        setOrganization(nextOrganization)
        setCourses(nextCourses)
      })
      .catch((error: unknown) => { if (active) setState(isMarketplaceNotFound(error) ? 'not-found' : 'error') })
    return () => { active = false }
  }, [page, retry, router, slug])

  if (state === 'not-found') return <MarketplaceNotFoundState resource="organization" />
  if (state === 'error') {
    return <MarketplaceErrorState reset={() => {
      setState('loading')
      setOrganization(null)
      setCourses(null)
      setRetry((value) => value + 1)
    }} />
  }
  if (!organization || !courses) return <MarketplaceGridSkeleton />

  return (
    <div>
      <Link href="/explore" className="mb-6 inline-flex items-center gap-2 rounded-md text-sm font-semibold text-slate-700 hover:text-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500">
        <ArrowLeft aria-hidden="true" className="h-4 w-4 rtl:rotate-180" /> Back to Explore
      </Link>
      <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm" aria-labelledby="organization-name">
        <div className="relative h-40 bg-gradient-to-br from-violet-100 via-slate-100 to-sky-100 sm:h-56">
          {organization.bannerUrl ? (
            <MarketplaceImage src={organization.bannerUrl} alt={`${organization.name} banner`} fallbackLabel={`${organization.name} banner unavailable`} sizes="100vw" priority />
          ) : null}
        </div>
        <div className="relative px-5 pb-7 sm:px-8">
          <div className="relative -mt-10 h-20 w-20 overflow-hidden rounded-2xl border-4 border-white bg-slate-100 shadow-sm sm:-mt-12 sm:h-24 sm:w-24">
            {organization.logoUrl ? (
              <MarketplaceImage src={organization.logoUrl} alt={`${organization.name} logo`} fallbackLabel={`${organization.name} logo unavailable`} sizes="96px" />
            ) : (
              <div className="flex h-full w-full items-center justify-center text-slate-500"><Building2 aria-hidden="true" className="h-9 w-9" /></div>
            )}
          </div>
          <div className="mt-5 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h1 id="organization-name" className="text-3xl font-bold tracking-tight text-slate-950">{organization.name}</h1>
              {organization.description ? <p className="mt-3 max-w-3xl leading-7 text-slate-600">{organization.description}</p> : null}
            </div>
            {organization.websiteUrl ? (
              <a href={organization.websiteUrl} target="_blank" rel="noreferrer" className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-slate-300 px-4 py-2.5 text-sm font-semibold text-slate-800 hover:border-violet-400 hover:text-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500">
                Visit website <ArrowUpRight aria-hidden="true" className="h-4 w-4" />
              </a>
            ) : null}
          </div>
        </div>
      </section>
      <section className="mt-10" aria-labelledby="organization-courses">
        <h2 id="organization-courses" className="text-2xl font-semibold text-slate-950">Public courses</h2>
        <p className="mt-2 text-slate-600">Explore free courses published by {organization.name}.</p>
        <div className="mt-6">
          {courses.items.length ? (
            <>
              <MarketplaceCourseGrid courses={courses.items} />
              <MarketplacePagination currentPage={courses.page} totalPages={courses.totalPages} pathname={`/explore/organizations/${encodeURIComponent(slug)}`} />
            </>
          ) : <MarketplaceEmptyState />}
        </div>
      </section>
    </div>
  )
}
