'use client'

import { ArrowLeft, Building2, Check } from 'lucide-react'
import Link from 'next/link'
import { useEffect, useState } from 'react'
import { getMarketplaceCourse, isMarketplaceNotFound } from '@services/marketplace/marketplace'
import type { MarketplaceCourseDetail as Course } from '@/types/marketplace'
import MarketplaceImage from './MarketplaceImage'
import { MarketplaceErrorState, MarketplaceGridSkeleton, MarketplaceNotFoundState } from './States'

export default function MarketplaceCourseDetail({ identifier }: { identifier: string }) {
  const [course, setCourse] = useState<Course | null>(null)
  const [state, setState] = useState<'loading' | 'error' | 'not-found'>('loading')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let active = true
    getMarketplaceCourse(identifier)
      .then((next) => { if (active) setCourse(next) })
      .catch((error: unknown) => { if (active) setState(isMarketplaceNotFound(error) ? 'not-found' : 'error') })
    return () => { active = false }
  }, [identifier, retry])

  if (state === 'not-found') return <MarketplaceNotFoundState resource="course" />
  if (state === 'error') {
    return <MarketplaceErrorState reset={() => {
      setState('loading')
      setCourse(null)
      setRetry((value) => value + 1)
    }} />
  }
  if (!course) return <MarketplaceGridSkeleton count={1} />

  return (
    <article>
      <Link href="/explore" className="mb-6 inline-flex items-center gap-2 rounded-md text-sm font-semibold text-slate-700 hover:text-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500">
        <ArrowLeft aria-hidden="true" className="h-4 w-4 rtl:rotate-180" /> Back to Explore
      </Link>
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1.35fr)_minmax(280px,0.65fr)] lg:items-start">
        <div>
          <div className="relative aspect-[16/9] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
            <MarketplaceImage
              src={course.thumbnailUrl}
              alt={course.thumbnailUrl ? `${course.title} course cover` : ''}
              fallbackLabel={`${course.title} course cover unavailable`}
              sizes="(max-width: 1024px) 100vw, 65vw"
              priority
            />
          </div>
          <div className="mt-8">
            <p className="text-sm font-semibold uppercase tracking-[0.16em] text-violet-700">Free public course</p>
            <h1 className="mt-3 text-3xl font-bold tracking-tight text-slate-950 sm:text-4xl">{course.title}</h1>
            <p className="mt-4 text-lg leading-8 text-slate-600">{course.description}</p>
          </div>
          {course.about ? (
            <section className="mt-10" aria-labelledby="about-course">
              <h2 id="about-course" className="text-2xl font-semibold text-slate-950">About this course</h2>
              <p className="mt-3 whitespace-pre-line leading-7 text-slate-700">{course.about}</p>
            </section>
          ) : null}
          {course.learnings.length ? (
            <section className="mt-10 rounded-2xl border border-slate-200 bg-white p-6" aria-labelledby="what-you-will-learn">
              <h2 id="what-you-will-learn" className="text-xl font-semibold text-slate-950">What you’ll learn</h2>
              <ul className="mt-4 grid gap-3 sm:grid-cols-2">
                {course.learnings.map((learning) => (
                  <li key={learning} className="flex gap-3 text-slate-700">
                    <Check aria-hidden="true" className="mt-1 h-4 w-4 shrink-0 text-emerald-600" />
                    <span>{learning}</span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
        <aside className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm lg:sticky lg:top-24" aria-label="Course organization">
          <Building2 aria-hidden="true" className="h-7 w-7 text-violet-700" />
          <p className="mt-4 text-sm text-slate-500">Published by</p>
          <Link href={`/explore/organizations/${encodeURIComponent(course.organization.slug)}`} className="mt-1 block rounded-sm text-xl font-semibold text-slate-950 hover:text-violet-700 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500">
            {course.organization.name}
          </Link>
          <p className="mt-5 border-t border-slate-100 pt-5 text-sm leading-6 text-slate-600">
            This is an open course. You can review its public curriculum without signing in.
          </p>
        </aside>
      </div>
    </article>
  )
}
