'use client'

import Image from 'next/image'
import Link from 'next/link'
import { BookOpen, ChevronLeft, ChevronRight } from 'lucide-react'

import { getUriWithOrg } from '@services/config/config'
import {
  getCourseThumbnailMediaDirectory,
  getUserAvatarMediaDirectory,
} from '@services/media/media'
import type {
  PublicCreator,
  PublicCreatorCourse,
} from '@services/marketplace/creators'

function coursePath(course: PublicCreatorCourse) {
  const courseId = course.course_uuid.replace(/^course_/, '')
  return getUriWithOrg(course.organization_slug, `/course/${courseId}`)
}

function CourseCard({ course }: { course: PublicCreatorCourse }) {
  const thumbnail = course.thumbnail_image
    ? getCourseThumbnailMediaDirectory(
        course.organization_uuid,
        course.course_uuid,
        course.thumbnail_image,
      )
    : '/empty_thumbnail.png'

  return (
    <article className="group overflow-hidden rounded-2xl border border-zinc-200 bg-white shadow-sm transition hover:-translate-y-0.5 hover:shadow-md">
      <Link className="block focus:outline-none focus-visible:ring-2 focus-visible:ring-black" href={coursePath(course)}>
        <div className="relative aspect-video overflow-hidden bg-zinc-100">
          <Image
            src={thumbnail}
            alt=""
            fill
            sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
            className="object-cover transition duration-300 group-hover:scale-[1.02]"
          />
        </div>
        <div className="space-y-2 p-5">
          <p className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
            {course.organization_slug}
          </p>
          <h3 className="line-clamp-2 text-lg font-bold leading-snug text-zinc-950" dir="auto">
            {course.name}
          </h3>
          {course.description && (
            <p className="line-clamp-3 text-sm leading-6 text-zinc-600" dir="auto">
              {course.description}
            </p>
          )}
          <span className="inline-flex items-center gap-2 pt-2 text-sm font-semibold text-zinc-950">
            <BookOpen aria-hidden="true" size={17} /> View course
          </span>
        </div>
      </Link>
    </article>
  )
}

function pageHref(username: string, page: number) {
  const path = `/creators/${encodeURIComponent(username)}`
  return page === 1 ? path : `${path}?page=${page}`
}

export default function CreatorProfile({ creator }: { creator: PublicCreator }) {
  const { courses } = creator
  const avatar = creator.profile_image
    ? getUserAvatarMediaDirectory(creator.public_id, creator.profile_image)
    : null
  const initials = creator.display_name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join('')

  return (
    <main className="min-h-screen bg-zinc-50 text-zinc-950">
      <div className="mx-auto w-full max-w-6xl px-4 py-10 sm:px-6 sm:py-16 lg:px-8">
        <header className="rounded-3xl border border-zinc-200 bg-white p-6 shadow-sm sm:p-10">
          <div className="flex flex-col items-start gap-6 sm:flex-row sm:items-center">
            <div className="relative flex h-24 w-24 shrink-0 items-center justify-center overflow-hidden rounded-full bg-zinc-950 text-2xl font-bold text-white sm:h-32 sm:w-32">
              {avatar ? (
                <Image
                  src={avatar}
                  alt={`${creator.display_name}'s profile image`}
                  fill
                  sizes="128px"
                  className="object-cover"
                  priority
                />
              ) : (
                <span aria-hidden="true">{initials || '?'}</span>
              )}
            </div>
            <div className="min-w-0 space-y-3">
              <div>
                <p className="text-sm font-medium text-zinc-500">Creator</p>
                <h1 className="break-words text-3xl font-bold tracking-tight sm:text-5xl" dir="auto">
                  {creator.display_name}
                </h1>
                <p className="mt-1 text-base text-zinc-500">@{creator.username}</p>
              </div>
              {creator.biography && (
                <p className="max-w-3xl whitespace-pre-line text-base leading-7 text-zinc-700" dir="auto">
                  {creator.biography}
                </p>
              )}
            </div>
          </div>
        </header>

        <section className="mt-10" aria-labelledby="creator-courses-heading">
          <div className="mb-5 flex items-end justify-between gap-4">
            <div>
              <h2 id="creator-courses-heading" className="text-2xl font-bold sm:text-3xl">
                Courses
              </h2>
              <p className="mt-1 text-sm text-zinc-600">
                {courses.total} {courses.total === 1 ? 'course' : 'courses'} available
              </p>
            </div>
          </div>

          {courses.items.length > 0 ? (
            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {courses.items.map((course) => (
                <CourseCard key={course.course_uuid} course={course} />
              ))}
            </div>
          ) : (
            <div className="rounded-2xl border border-dashed border-zinc-300 bg-white p-8 text-center text-zinc-600">
              No courses on this page.
            </div>
          )}

          {courses.total_pages > 1 && (
            <nav className="mt-8 flex items-center justify-center gap-3" aria-label="Course pages">
              {courses.page > 1 && (
                <Link
                  href={pageHref(creator.username, courses.page - 1)}
                  className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-zinc-300 bg-white px-4 text-sm font-semibold hover:bg-zinc-100"
                  rel="prev"
                >
                  <ChevronLeft aria-hidden="true" size={17} /> Previous
                </Link>
              )}
              <span className="px-2 text-sm text-zinc-600" aria-current="page">
                Page {courses.page} of {courses.total_pages}
              </span>
              {courses.page < courses.total_pages && (
                <Link
                  href={pageHref(creator.username, courses.page + 1)}
                  className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-zinc-300 bg-white px-4 text-sm font-semibold hover:bg-zinc-100"
                  rel="next"
                >
                  Next <ChevronRight aria-hidden="true" size={17} />
                </Link>
              )}
            </nav>
          )}
        </section>
      </div>
    </main>
  )
}
