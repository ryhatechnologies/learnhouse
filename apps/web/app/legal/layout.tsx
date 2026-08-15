import React from 'react'
import Link from 'next/link'

/**
 * Shared shell for the legal pages.
 *
 * These routes exist because the auth and copyright footers assert "you agree to
 * [Brand Name]'s Terms of Service" — that link has to resolve to OUR terms. It
 * previously fell back to the upstream project's terms, which is a contract with
 * a company we are not party to.
 */
export default function LegalLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <div className="min-h-screen bg-slate-50">
      <div className="mx-auto w-full max-w-3xl px-6 py-12">
        <Link
          href="/"
          className="text-sm font-medium text-slate-500 transition-colors hover:text-slate-800"
        >
          ← Back to home
        </Link>
        <article className="mt-6 rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
          {children}
        </article>
      </div>
    </div>
  )
}
