import React from 'react'
import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Terms of Service',
  // Not indexable while the content is a placeholder: an unreviewed terms page
  // in search results is worse than none.
  robots: { index: false, follow: false },
}

/**
 * Terms of Service.
 *
 * DELIBERATELY A PLACEHOLDER. The auth footer tells users they agree to these
 * terms, so this route must resolve — but the content has to come from a
 * qualified lawyer, not from a template. Drafting binding terms here would
 * produce a document that is unenforceable at best and misleading at worst,
 * particularly around refunds, tax, and creator payouts where the platform
 * already moves real money.
 *
 * Replace this body with counsel-approved copy before accepting live payments.
 */
export default function TermsPage() {
  return (
    <>
      <h1 className="text-2xl font-bold text-slate-900">Terms of Service</h1>

      <div
        role="note"
        className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
      >
        <p className="font-semibold">These terms are not final.</p>
        <p className="mt-1">
          This platform is in pre-launch. The terms governing your use of the
          service are being prepared with legal counsel and will be published
          here before any paid enrolment is accepted.
        </p>
      </div>

      <section className="mt-6 space-y-4 text-sm leading-relaxed text-slate-700">
        <p>
          Until final terms are published, the following applies to anyone using
          this pre-launch service:
        </p>
        <ul className="list-disc space-y-2 pl-5">
          <li>
            The service is provided as-is for evaluation, without warranty of
            availability or fitness for any particular purpose.
          </li>
          <li>
            Access is limited to adults aged 18 and over.
          </li>
          <li>
            Paid enrolment is not open. Do not submit payment details.
          </li>
          <li>
            Content you upload remains yours. You are responsible for holding the
            rights to anything you publish here.
          </li>
          <li>
            We may suspend accounts that abuse the service, and may remove
            content that is unlawful or infringing.
          </li>
        </ul>
        <p>
          Questions about these terms can be sent to the contact address
          configured for this deployment.
        </p>
      </section>
    </>
  )
}
