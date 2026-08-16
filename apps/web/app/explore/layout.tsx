import type { Metadata } from 'next'
import Link from 'next/link'
import Image from 'next/image'

export const metadata: Metadata = {
  title: {
    default: 'Explore free courses | LearnHouse',
    template: '%s | LearnHouse Explore',
  },
  description: 'Discover free public courses from organizations in the LearnHouse community.',
  robots: { index: true, follow: true },
}

export default function ExploreLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-950">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8">
          <Link href="/explore" className="rounded-md focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-500" aria-label="LearnHouse Explore home">
            <Image src="/black_logo.png" alt="LearnHouse" width={139} height={42} className="h-8 w-auto" priority />
          </Link>
          <span className="rounded-full bg-violet-50 px-3 py-1 text-xs font-semibold uppercase tracking-wider text-violet-700">Explore</span>
        </div>
      </header>
      <main className="mx-auto w-full max-w-7xl px-4 py-8 sm:px-6 sm:py-12 lg:px-8">{children}</main>
      <footer className="border-t border-slate-200 bg-white">
        <div className="mx-auto max-w-7xl px-4 py-8 text-sm text-slate-600 sm:px-6 lg:px-8">
          Free public learning, shared by the LearnHouse community.
        </div>
      </footer>
    </div>
  )
}
