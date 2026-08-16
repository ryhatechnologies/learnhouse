import Link from 'next/link'

export function CreatorProfileSkeleton() {
  return (
    <main className="min-h-screen bg-zinc-50" aria-busy="true" aria-label="Loading creator profile">
      <div className="mx-auto max-w-6xl animate-pulse px-4 py-10 sm:px-6 sm:py-16 lg:px-8">
        <div className="rounded-3xl border border-zinc-200 bg-white p-6 sm:p-10">
          <div className="flex flex-col gap-6 sm:flex-row sm:items-center">
            <div className="h-24 w-24 rounded-full bg-zinc-200 sm:h-32 sm:w-32" />
            <div className="w-full max-w-xl space-y-3">
              <div className="h-4 w-20 rounded bg-zinc-200" />
              <div className="h-10 w-2/3 rounded bg-zinc-200" />
              <div className="h-5 w-1/3 rounded bg-zinc-200" />
            </div>
          </div>
        </div>
        <div className="mt-10 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {[0, 1, 2].map((item) => (
            <div key={item} className="aspect-[4/3] rounded-2xl bg-zinc-200" />
          ))}
        </div>
      </div>
    </main>
  )
}

export function CreatorProfileNotFound() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4">
      <div className="max-w-md rounded-3xl border border-zinc-200 bg-white p-8 text-center shadow-sm sm:p-10">
        <p className="text-sm font-semibold uppercase tracking-wide text-zinc-500">404</p>
        <h1 className="mt-2 text-3xl font-bold">Creator not found</h1>
        <p className="mt-3 leading-7 text-zinc-600">
          This creator is unavailable or does not have any public courses.
        </p>
        <Link className="mt-6 inline-flex min-h-11 items-center rounded-lg bg-black px-5 font-semibold text-white" href="/">
          Go to homepage
        </Link>
      </div>
    </main>
  )
}

export function CreatorProfileError({ reset, reference }: { reset: () => void; reference?: string }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-zinc-50 px-4">
      <div className="max-w-md rounded-3xl border border-zinc-200 bg-white p-8 text-center shadow-sm sm:p-10">
        <h1 className="text-3xl font-bold">We could not load this creator</h1>
        <p className="mt-3 leading-7 text-zinc-600">Please try again in a moment.</p>
        {reference && <p className="mt-2 text-xs text-zinc-400">Reference: {reference}</p>}
        <button
          type="button"
          onClick={reset}
          className="mt-6 min-h-11 rounded-lg bg-black px-5 font-semibold text-white"
        >
          Try again
        </button>
      </div>
    </main>
  )
}
