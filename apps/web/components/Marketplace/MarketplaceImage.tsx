'use client'

import Image from 'next/image'
import { ImageIcon } from 'lucide-react'
import { useState } from 'react'

interface MarketplaceImageProps {
  src: string | null
  alt: string
  className?: string
  sizes: string
  fallbackLabel: string
  priority?: boolean
}

export default function MarketplaceImage({
  src,
  alt,
  className = '',
  sizes,
  fallbackLabel,
  priority = false,
}: MarketplaceImageProps) {
  const [failed, setFailed] = useState(false)

  if (!src || failed) {
    return (
      <div
        className={`flex h-full w-full items-center justify-center bg-gradient-to-br from-violet-100 via-slate-100 to-sky-100 text-slate-500 ${className}`}
        role="img"
        aria-label={fallbackLabel}
      >
        <ImageIcon aria-hidden="true" className="h-9 w-9" />
      </div>
    )
  }

  return (
    <Image
      src={src}
      alt={alt}
      fill
      sizes={sizes}
      priority={priority}
      className={`object-cover ${className}`}
      onError={() => { setFailed(true) }}
    />
  )
}
