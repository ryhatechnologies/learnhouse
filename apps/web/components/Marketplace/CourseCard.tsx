import { ArrowUpRight, Building2 } from 'lucide-react'
import Link from 'next/link'
import type { MarketplaceCourseCard as Course } from '@/types/marketplace'
import MarketplaceImage from './MarketplaceImage'

export default function MarketplaceCourseCard({ course }: { course: Course }) {
  return (
    <article className="group flex min-w-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm transition hover:-translate-y-0.5 hover:border-slate-300 hover:shadow-md focus-within:ring-2 focus-within:ring-violet-500 focus-within:ring-offset-2">
      <Link
        href={`/explore/courses/${encodeURIComponent(course.identifier)}`}
        className="relative block aspect-[16/9] overflow-hidden focus:outline-none"
        aria-label={`View ${course.title}`}
      >
        <MarketplaceImage
          src={course.thumbnailUrl}
          alt={course.thumbnailUrl ? `${course.title} course cover` : ''}
          fallbackLabel={`${course.title} course cover unavailable`}
          sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
          className="transition duration-300 group-hover:scale-[1.02]"
        />
      </Link>
      <div className="flex flex-1 flex-col p-5">
        <div className="mb-3 flex items-center gap-2 text-sm text-slate-600">
          <Building2 aria-hidden="true" className="h-4 w-4 shrink-0" />
          <Link
            href={`/explore/organizations/${encodeURIComponent(course.organization.slug)}`}
            className="truncate rounded-sm font-medium hover:text-violet-700 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
          >
            {course.organization.name}
          </Link>
        </div>
        <h2 className="text-lg font-semibold leading-snug text-slate-950">
          <Link
            href={`/explore/courses/${encodeURIComponent(course.identifier)}`}
            className="rounded-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
          >
            {course.title}
          </Link>
        </h2>
        <p className="mt-2 line-clamp-3 text-sm leading-6 text-slate-600">
          {course.description || 'Explore this free course from the LearnHouse community.'}
        </p>
        <Link
          href={`/explore/courses/${encodeURIComponent(course.identifier)}`}
          className="mt-auto inline-flex w-fit items-center gap-1.5 rounded-sm pt-5 text-sm font-semibold text-violet-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500"
        >
          View course <ArrowUpRight aria-hidden="true" className="h-4 w-4" />
        </Link>
      </div>
    </article>
  )
}
