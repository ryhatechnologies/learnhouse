import type { Metadata } from 'next'
import AdminProviders from './providers'
import React from 'react'

export const dynamic = 'force-dynamic'

export const metadata: Metadata = {
  title: {
    template: '%s | [Brand Name] Admin',
    default: '[Brand Name] Admin',
  },
}

/**
 * Wraps everything under /admin, including /admin/login.
 *
 * The Enterprise-mode gate that used to sit here returned an "EE required" screen
 * whenever the instance reported `oss`, which made the entire superadmin console
 * unreachable — including the organization management surface this platform's
 * multi-tenant model depends on. The backend endpoints it calls now exist
 * (src/routers/superadmin_orgs.py), so the block only hid working functionality.
 *
 * SECURITY: this layout was never the authorization boundary and removing it does
 * not widen access. Every superadmin API route depends on `require_superadmin`,
 * which resolves `User.is_superadmin` from the database on each request, rejects
 * anonymous callers with 401, refuses org-scoped API tokens, and invalidates a
 * superadmin token as soon as its creator is demoted. A non-superadmin who
 * reaches these pages sees them fail against the API rather than gaining
 * anything — the server is what decides, not this component.
 */
export default async function AdminRootLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return <AdminProviders>{children}</AdminProviders>
}
