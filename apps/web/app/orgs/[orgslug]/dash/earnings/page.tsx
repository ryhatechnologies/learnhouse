'use client'

import React from 'react'
import { motion } from 'motion/react'
import { Breadcrumbs } from '@components/Objects/Breadcrumbs/Breadcrumbs'
import { useOrg } from '@components/Contexts/OrgContext'
import EarningsPage from '@components/Dashboard/Pages/Earnings/EarningsPage'

/**
 * Creator earnings dashboard.
 *
 * Deliberately a separate route from /dash/payments/*, which is blocked entirely
 * in OSS mode: that page returns a FeatureGate with empty children because it
 * calls the Enterprise payments API, which is not present in this repository.
 *
 * This page reads the commerce endpoints built here instead
 * (/orgs/{id}/earnings/*), so it works without an Enterprise licence and is NOT
 * feature-gated.
 */
export default function DashEarningsPage() {
  const org = useOrg() as any

  return (
    <div className="h-full w-full bg-[#f8f8f8]">
      <div className="pl-10 pr-10 tracking-tight bg-[#fcfbfc] z-10 nice-shadow">
        <div className="pt-10 flex flex-col pb-3">
          <div className="flex flex-col pb-3">
            <Breadcrumbs />
            <div className="w-100 flex justify-between">
              <div className="pt-3 flex font-bold text-4xl tracking-tighter">
                Earnings
              </div>
            </div>
          </div>
        </div>
      </div>

      <motion.div
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.2 }}
        className="h-6 flex-grow ml-10 mr-10 mt-7"
      >
        <EarningsPage orgId={org?.id} />
      </motion.div>
    </div>
  )
}
