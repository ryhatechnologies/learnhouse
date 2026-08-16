'use client'

import { CreatorProfileError } from '@components/Marketplace/CreatorProfile/CreatorProfileState'

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return <CreatorProfileError reset={reset} reference={error.digest} />
}
