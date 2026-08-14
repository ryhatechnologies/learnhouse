'use client'

type [Brand Name]SpinnerProps = {
  size?: number
  className?: string
}

function [Brand Name]Spinner({ size = 44, className = '' }: [Brand Name]SpinnerProps) {
  return (
    <div className={`flex items-center justify-center ${className}`} style={{ width: size, height: size }}>
      <div
        className="w-full h-full rounded-full animate-spin"
        style={{
          border: '2.5px solid transparent',
          borderTopColor: '#a1a1aa',
          animationDuration: '0.9s',
        }}
      />
    </div>
  )
}

export default [Brand Name]Spinner
