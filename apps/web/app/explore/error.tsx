'use client'

import { MarketplaceErrorState } from '@components/Marketplace/States'

export default function ExploreError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return <MarketplaceErrorState reset={reset} />
}
