import React from 'react'
import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Privacy Policy',
  // Not indexable while the content is a placeholder: an unreviewed privacy
  // policy in search results is worse than none.
  robots: { index: false, follow: false },
}

/**
 * Privacy Policy.
 *
 * DELIBERATELY A PLACEHOLDER, for the same reason as the terms page: the auth
 * footer links here, so the route must resolve, but a privacy policy makes
 * specific legal representations about data handling, retention, and transfer.
 * Inventing those would state things about our processing that may not be true —
 * which is exactly the kind of claim regulators act on.
 *
 * India's DPDP Act obligations in particular (notice, consent, grievance officer,
 * retention limits) need a counsel-reviewed document, not a template.
 *
 * Replace this body with counsel-approved copy before accepting live payments.
 */
export default function PrivacyPage() {
  return (
    <>
      <h1 className="text-2xl font-bold text-slate-900">Privacy Policy</h1>

      <div
        role="note"
        className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
      >
        <p className="font-semibold">This policy is not final.</p>
        <p className="mt-1">
          This platform is in pre-launch. A complete privacy policy, including the
          disclosures required under India&apos;s Digital Personal Data Protection
          Act, is being prepared with legal counsel and will be published here
          before any paid enrolment is accepted.
        </p>
      </div>

      <section className="mt-6 space-y-4 text-sm leading-relaxed text-slate-700">
        <h2 className="text-base font-semibold text-slate-900">
          What this pre-launch service collects
        </h2>
        <ul className="list-disc space-y-2 pl-5">
          <li>
            <span className="font-medium">Account details</span> — the email
            address and name you provide when registering, used to identify your
            account and send transactional email.
          </li>
          <li>
            <span className="font-medium">Learning activity</span> — which
            lessons you open and complete, so your progress can be shown back to
            you and a certificate issued.
          </li>
          <li>
            <span className="font-medium">Session and security records</span> —
            sign-in events and device information, kept to detect account abuse.
          </li>
        </ul>

        <h2 className="text-base font-semibold text-slate-900">
          What it does not do
        </h2>
        <ul className="list-disc space-y-2 pl-5">
          <li>Sell personal data.</li>
          <li>
            Take payment. Paid enrolment is closed, so no card or bank details
            are collected.
          </li>
        </ul>

        <h2 className="text-base font-semibold text-slate-900">Your data</h2>
        <p>
          You can request a copy of your data or ask for your account to be
          deleted by contacting the address configured for this deployment.
          Deleting an account removes your profile and learning records.
        </p>
      </section>
    </>
  )
}
