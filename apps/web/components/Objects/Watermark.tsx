import Link from 'next/link'
import React from 'react'
import { useOrg } from '../Contexts/OrgContext'
import { useTranslation } from 'react-i18next'
import { usePlan } from '@components/Hooks/usePlan'
import { getDeploymentMode } from '@services/config/config'
import { brandLinkProps, brandWebsiteUrl } from '@/lib/brand'

function Watermark() {
    const { t } = useTranslation()
    const org = useOrg() as any

    const mode = getDeploymentMode()
    const plan = usePlan()
    const watermarkConfig = org?.config?.config?.customization?.general?.watermark ?? org?.config?.config?.general?.watermark

    // Visibility rules, in priority order:
    //   1. EE         → always hidden (white-label is part of the EE license).
    //   2. SaaS free  → always shown (free tier is branded).
    //   3. Otherwise  → respect the admin's toggle (default on).
    if (mode === 'ee') return null
    const showWatermark = plan === 'free' || watermarkConfig !== false
    if (!showWatermark) return null

    // Renders our own brand name as text, not the upstream wordmark.
    //
    // Two problems with the original: it linked every page of our product to the
    // upstream project's marketing site, and it drew their wordmark from
    // lrn-text.svg. That SVG has no matching text string — the name is vector
    // paths — so a text search for the brand does not find it. Continuing to
    // display their wordmark to represent OUR platform would be trademark
    // infringement, which is worse than the link.
    //
    // Attribution for the underlying code lives where the licence requires it:
    // LICENSE and NOTICE.md in the repository. A promotional UI badge is not a
    // copyright notice, so replacing it is permitted.
    return (
        <div className='fixed bottom-8 end-8 z-50'>
            <Link {...brandLinkProps(brandWebsiteUrl())} className="flex items-center cursor-pointer bg-white/80 backdrop-blur-lg text-gray-700 rounded-2xl p-2 light-shadow text-xs px-5 font-semibold space-x-2">
                <p>{t('common.made_with')}</p>
                <span className="font-bold">{org?.name ?? '[Brand Name]'}</span>
            </Link>
        </div>
    )
}

export default Watermark