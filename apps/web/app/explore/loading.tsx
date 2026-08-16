import { MarketplaceGridSkeleton } from '@components/Marketplace/States'

export default function ExploreLoading() {
  return (
    <div>
      <div className="mb-10 h-72 animate-pulse rounded-3xl bg-slate-200" />
      <MarketplaceGridSkeleton />
    </div>
  )
}
